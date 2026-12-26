#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <unordered_map>

// Incremental fingerprints only select a bucket. Every hit is checked byte for byte.
static uint64_t token(int i, uint32_t word) {
    uint64_t x=(uint64_t(i)<<32)|word;
    x=(x^(x>>30))*0xbf58476d1ce4e5b9ULL;
    x=(x^(x>>27))*0x94d049bb133111ebULL;
    return x^(x>>31);
}

extern "C" __declspec(dllexport) int pulses_v1(
    int n, int width, int h, int k, int reuseZero,
    const int32_t *tail, const int32_t *edits, const int32_t *starts,
    const int32_t *table, int32_t *out, int32_t *inverse, int32_t *first, int32_t *delay) {
    if (n<1 || width<1 || width>h || k<1 || k>1024 || h>1000000 ||
        int64_t(n)*k*h>10000000) return -1;
    const size_t bytes=h*4*sizeof(int32_t);
    std::unordered_multimap<uint64_t,int> buckets;
    buckets.reserve(n*k);
    int count=0;
    for (int i=0;i<n;++i) {
        int start=starts[i];
        if (start<0 || start>width) return -1;
        int32_t *base=out+i*k*h*4;
        std::memcpy(base,edits+i*width*4,width*16);
        std::memcpy(base+width*4,tail+width*4,(h-width)*16);
        uint64_t initial=0;
        for (int t=0;t<h*4;++t) initial^=token(t,base[t]);
        for (int j=0;j<k;++j) {
            const int q=i*k+j;
            int32_t *dest=base+j*h*4;
            if (j) std::memcpy(dest,base,bytes);
            const int offset=table[3*j], length=table[3*j+1], delta=table[3*j+2];
            if (offset<0 || offset>1000000 || length<0 || length>1000000) return -1;
            uint64_t key=initial;
            bool changed=false;
            int earliest=h;
            for (int f=start+offset;f<std::min(h,start+offset+length);++f) {
                const int col=4*f+1;
                float old;
                std::memcpy(&old,base+col,4);
                const float updated=float(std::clamp(double(std::nearbyint(old*7.f))+delta,-7.,7.)/7.);
                std::memcpy(dest+col,&updated,4);
                if (updated!=old) changed=true;
                if (base[col]!=dest[col]) {
                    key^=token(col,base[col])^token(col,dest[col]);
                    earliest=std::min(earliest,f);
                }
            }
            inverse[q]=-1;
            if (!changed && (j || reuseZero)) continue;
            const auto range=buckets.equal_range(key);
            for (auto it=range.first;it!=range.second;++it) {
                const int idx=it->second;
                if (!std::memcmp(out+first[idx]*h*4,dest,bytes)) {
                    inverse[q]=idx;
                    break;
                }
            }
            if (inverse[q]<0) {
                buckets.emplace(key,count);
                first[count]=q;
                delay[count]=earliest-start;
                inverse[q]=count++;
            }
        }
    }
    return count;
}
