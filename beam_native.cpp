// Optional in-process kernels for standard ghost-based CPU beam searches.
// The caller owns the buffers. No physics, scoring, or RNG seeding lives here.
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <numbers>
#include <unordered_map>
#include <vector>

using I = int32_t;
using U = uint32_t;
#define API extern "C" __declspec(dllexport) int
API beam_abi() { return 1; }

namespace {
enum Kind { Ghost, GhostMutation, Graft, GraftMutation };
struct Empty {};
struct Range {};
struct Draws {
    const U* words;
    int size, pos=0;
    int below(U n) {
        if(n==1) return 0;
        while(pos<size) {
            uint64_t product=uint64_t(words[pos++])*n;
            if(U(product)>=U(-n)%n) return int(product>>32);
        }
        throw Empty{};
    }
};
void mutate(I* target,int seg,Draws& rng) {
    constexpr int delta[]={-3,-2,-1,1,2,3};
    const int runs=1+rng.below(3);
    for(int r=0;r<runs;++r) {
        int first=rng.below(seg);
        int last=std::min(seg,first+1+rng.below(5));
        int shift=delta[rng.below(6)];
        for(int t=first;t<last;++t) {
            I& bits=target[t*4+1];
            int x=int(std::round(std::bit_cast<float>(bits)*7.f));
            bits=std::bit_cast<I>(float(std::clamp(x+shift,-7,7))/7.f);
        }
    }
}
// Each track row holds x, z and the running maximum of completion.
int align(const double* track,int n,const double* node,int window) {
    int left=0,right=n;
    while(left<right) {
        int mid=left+(right-left)/2;
        if(track[3*mid+2]<node[4]) left=mid+1;
        else right=mid;
    }
    int k=std::min(left,n-1);
    int best=std::max(0,k-window);
    double dist=INFINITY;
    for(int i=best;i<std::min(n,k+window+1);++i) {
        double dx=track[3*i]-node[2],dz=track[3*i+1]-node[3];
        double d=dx*dx+dz*dz;
        if(d<dist) { best=i; dist=d; }
    }
    return best;
}
}

// Config: parent count, ghost count, padded length, padding, frame, segment,
// lookahead, window, mutations, graft mutations, shift count, grafts, capacity.
API beam_build(const I* cfg,const double* nodes,const double* tracks,const I* offsets,
               const I* ga,const I* gn,const I* shifts,const U* words,int word_count,
               I* raw,I* meta,I* parents,I* consumed) noexcept {
    try {
        std::array<I,13> options;
        std::copy_n(cfg,13,options.begin());
        auto [N,G,T,pad,frame,S,L,W,M,GM,H,grafts,cap] = options;
        Draws rng{words,word_count};
        int count=0;
        for(int p=0;p<N;++p) {
            const auto* node=nodes+5*p;
            int lineage=int(node[1]);
            auto emit=[&](int g,int t,Kind kind) {
                const int start=t+pad;
                if(g<0 || g>=G || start<0 || start>T-S-L || count>=cap) throw Range{};
                const bool neutral=kind==Ghost || kind==GhostMutation;
                const size_t at=(size_t(g)*T+start)*4;
                I* dst=raw+size_t(count)*(S+L)*4;
                std::memcpy(dst,(neutral?gn:ga)+at,S*4*sizeof(I));
                if(L) std::memcpy(dst+4*S,ga+at+4*S,L*4*sizeof(I));
                if(kind==GhostMutation || kind==GraftMutation) mutate(dst,S,rng);
                parents[count]=I(node[0]);
                meta[3*count]=p;
                meta[3*count+1]=kind;
                meta[3*count+2]=kind==Ghost ? lineage : -1;
                ++count;
            };
            if(lineage>=0) {
                emit(lineage,frame,Ghost);
                for(int i=0;i<M;++i) emit(lineage,frame,GhostMutation);
            }
            if(grafts) for(int g=0;g<G;++g) {
                if(g==lineage) continue;
                int k=align(tracks+size_t(3)*offsets[g],offsets[g+1]-offsets[g],node,W);
                for(int j=0;j<H;++j) emit(g,k+shifts[j],Graft);
                for(int j=0;j<GM;++j) emit(g,k,GraftMutation);
            }
        }
        *consumed=rng.pos;
        return count;
    } catch(const Empty&) { return -1; } catch(...) { return -2; }
}

namespace {
using Key=std::array<int64_t,5>;
struct Hash {
    size_t operator()(const Key& k) const noexcept {
        size_t h=0;
        for(auto v:k) h ^= size_t(v)+0x9e3779b97f4a7c15ULL+(h<<6)+(h>>2);
        return h;
    }
};
struct Ambiguous {};
int heading(const double* r) {
    double x=2*(r[5]*r[7]+r[8]*r[6]), z=1-2*(r[5]*r[5]+r[6]*r[6]);
    double bin=std::atan2(x,z)*(36/std::numbers::pi);
    // Let Python settle rounding-boundary cases across different libm builds.
    if(std::abs(bin-std::floor(bin)-.5)<1e-11) throw Ambiguous{};
    return (int(std::nearbyint(bin))+72)%72;
}
bool same_variant(const double* a,const double* b) {
    auto sign=[](double v){return (v>0)-(v<0);};
    return std::floor(a[3]/20)==std::floor(b[3]/20) &&
        (I(a[13])&0x3fffc)==(I(b[13])&0x3fffc) &&
        std::floor(a[11]/90)==std::floor(b[11]/90) &&
        std::floor(a[16]/100)==std::floor(b[16]/100) &&
        I(a[15])==I(b[15]) && sign(a[12])==sign(b[12]) &&
        heading(a)==heading(b);
}
}
API beam_select(int n,int parent_count,int width,int cap,int diverse,int mt,
                const I* meta,const I* done,const double* scores,const double* rows,I* chosen) noexcept {
    try {
        std::vector<int> order;
        order.reserve(n);
        for(int c=0;c<n;++c) if(done[c]<0) {
            if(!std::isfinite(scores[c])) return -1;
            order.push_back(c);
        }
        std::stable_sort(order.begin(),order.end(),[&](int a,int b){return scores[a]>scores[b];});
        std::vector<int> per_parent(parent_count,0);
        std::vector<std::pair<int,int>> protected_ghosts;
        std::unordered_map<Key,int,Hash> seen;
        seen.reserve(std::min(n,width));
        int extra=diverse?width/8:0,used=0;
        for(int c:order) {
            int p=meta[3*c],lineage=meta[3*c+2];
            if(lineage>=0) {
                auto it=std::find_if(protected_ghosts.begin(),protected_ghosts.end(),
                                     [=](const auto& e){return e.first==lineage;});
                if(it==protected_ghosts.end()) protected_ghosts.emplace_back(lineage,c);
                else it->second=c;
            }
            if(p<0 || p>=parent_count) return -1;
            if(used>=width || per_parent[p]>=cap) continue;
            const double* r=rows+20*c;
            for(int j:{2,3,4,5,6,7,8,9,10,11,12,13,15,16})
                if(!(std::abs(r[j])<2.e9)) return -1;
            Key key{int64_t(std::floor(r[2]/10)),int64_t(std::floor(r[4]/10)),
                    int64_t(std::floor(r[9]/2)),int64_t(r[10]),mt?int64_t(std::floor(r[11]/90)):0};
            auto [it,first]=seen.emplace(key,c);
            if(!first) {
                if(!extra || it->second<0 || same_variant(r,rows+20*it->second)) continue;
                it->second=-1;
                --extra;
            }
            ++per_parent[p];
            chosen[used++]=c;
        }
        for(auto [lineage,c]:protected_ghosts)
            if(std::find(chosen,chosen+used,c)==chosen+used) chosen[used++]=c;
        return used;
    } catch(...) { return -1; }
}
