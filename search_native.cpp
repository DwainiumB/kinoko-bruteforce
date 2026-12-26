#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <memory>
#include <vector>
#include <unordered_map>

namespace {
// Keep CPython's random stream, including rejection sampling, exactly as in Random.choice.
struct Draw {
    PyObject *rng;
    bool failed = false;
    int below(int n) {
        if (failed) return 0;
        PyObject *obj = PyObject_CallMethod(rng, "_randbelow", "i", n);
        if (!obj) { failed = true; return 0; }
        long result = PyLong_AsLong(obj);
        Py_DECREF(obj);
        if (result < 0 || result >= n) {
            failed = true;
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "invalid random index");
            return 0;
        }
        return static_cast<int>(result);
    }
    double unit() {
        if (failed) return false;
        PyObject *obj = PyObject_CallMethod(rng, "random", nullptr);
        if (!obj) { failed = true; return false; }
        double result = PyFloat_AsDouble(obj);
        Py_DECREF(obj);
        if (PyErr_Occurred()) failed = true;
        if (!(result>=0 && result<1)) {
            failed=true;
            PyErr_SetString(PyExc_ValueError,"invalid random draw");
            return 0;
        }
        return result;
    }
    bool chance(double p) {
        return unit()<p;
    }
};

void mutate_data(int32_t *data,int n,Draw &draw,bool explore) {
    constexpr int lengths[] = {1,1,2,3,5,10,25};
    constexpr int large[] = {-3,-2,-1,1,2,3};
    constexpr int small[] = {-2,-1,-1,1,1,2};
    const int pick = draw.below(3);
    const int count = explore ? 1+pick : 1+(pick==2);
    for (int round=0; round<count && !draw.failed; ++round) {
        const int start=draw.below(n);
        const int stop=std::min(n,start+lengths[draw.below(explore ? 7 : 5)]);
        if (draw.chance(.18)) {
            // Select the same ordered transition without allocating numpy.diff and nonzero.
            auto edge=[&](int i){ return (data[4*i]^data[4*(i-1)]) & 2; };
            int edges=0;
            for (int i=1; i<n; ++i) edges += edge(i)!=0;
            if (edges) {
                int target=draw.below(edges);
                int i=1;
                while (i<n && (!edge(i) || target--)) ++i;
                if (i==n) continue;
                int dst=i,src=i-1;
                if (!draw.chance(.5)) std::swap(dst,src);
                data[dst*4]=(data[dst*4]&~10)|(data[src*4]&10);
                continue;
            }
        }
        int axis=explore && draw.chance(.25) ? 2 : 1;
        const bool replace=explore && draw.chance(.25);
        int value=replace ? draw.below(15)-7 : (explore ? large : small)[draw.below(6)];
        for (int i=start;i<stop;++i) {
            auto &bits=data[i*4+axis];
            float x;
            std::memcpy(&x,&bits,sizeof(x));
            x=replace ? value/7.f : std::clamp(std::nearbyint(x*7.f)+value,-7.f,7.f)/7.f;
            std::memcpy(&bits,&x,sizeof(x));
        }
    }
}

PyObject *mutate(PyObject *, PyObject *args) {
    PyObject *array, *rng;
    int explore;
    if (!PyArg_ParseTuple(args, "OOp", &array, &rng, &explore)) return nullptr;
    Py_buffer buf;
    if (PyObject_GetBuffer(array, &buf, PyBUF_WRITABLE | PyBUF_C_CONTIGUOUS | PyBUF_FORMAT) < 0)
        return nullptr;
    if (buf.ndim != 2 || buf.shape[1] != 4 || buf.shape[0] < 1 || buf.shape[0] > 1000000 ||
        buf.itemsize != 4 || (std::strcmp(buf.format, "i") != 0 && std::strcmp(buf.format, "l") != 0) ||
        reinterpret_cast<uintptr_t>(buf.buf) % alignof(int32_t) != 0) {
        PyBuffer_Release(&buf);
        PyErr_SetString(PyExc_ValueError, "expected a writable contiguous int32 (frames,4) buffer");
        return nullptr;
    }
    const int n = static_cast<int>(buf.shape[0]);
    auto *data = static_cast<int32_t *>(buf.buf);
    Draw draw{rng};
    mutate_data(data,n,draw,explore);
    PyBuffer_Release(&buf);
    if (draw.failed) return nullptr;
    Py_RETURN_NONE;
}
struct Drop { void operator()(PyObject *p) const { Py_XDECREF(p); } };
using Ref=std::unique_ptr<PyObject,Drop>;

PyObject *invalid(const char *message) {
    if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError,message);
    return nullptr;
}

PyObject *breed(PyObject *,PyObject *args) try {
    PyObject *groups,*fitness,*rngs,*stalls;
    int gen;
    if (!PyArg_ParseTuple(args,"O!O!O!O!i",&PyTuple_Type,&groups,&PyDict_Type,&fitness,
                          &PyTuple_Type,&rngs,&PyTuple_Type,&stalls,&gen)) return nullptr;
    const auto count=PyTuple_GET_SIZE(groups);
    if (PyTuple_GET_SIZE(rngs)!=count || PyTuple_GET_SIZE(stalls)!=count || !PyDict_Size(fitness))
        return invalid("inconsistent population");

    // Keep original scores for Python's exact round(value,4) and stall history.
    Ref keys(PyDict_Keys(fitness)), values(PyDict_Values(fitness)), index(PyDict_New());
    Ref result(PyList_New(0)), updates(PyList_New(0));
    if (!keys || !values || !index || !result || !updates) return nullptr;
    auto key=[&](int j){return PyList_GET_ITEM(keys.get(),j);};
    auto score=[&](int j){return PyList_GET_ITEM(values.get(),j);};
    const auto size=PyList_GET_SIZE(keys.get());
    if (!size || size>INT_MAX || PyList_GET_SIZE(values.get())!=size)
        return invalid("invalid fitness table");
    std::vector<double> scores(size);
    int champion=0, width=0;
    for (int j=0;j<size;++j) {
        if (!PyBytes_CheckExact(key(j))) return invalid("expected bytes");
        auto bytes=PyBytes_GET_SIZE(key(j));
        if (bytes<16 || bytes>16000000 || bytes%16 || (j && bytes!=width))
            return invalid("inconsistent frame buffers");
        width=int(bytes);
        Ref id(PyLong_FromLong(j));
        if (!id || PyDict_SetItem(index.get(),key(j),id.get())<0) return nullptr;
        scores[j]=PyFloat_AsDouble(score(j));
        if (PyErr_Occurred() || std::isnan(scores[j])) return invalid("invalid fitness");
        if (scores[j]>scores[champion]) champion=j;
    }
    const int frames=width/16;
    std::vector<int32_t> child(frames*4);
    std::vector<Py_ssize_t> seen(size,-1);
    long long cross=0,migrations=0,restarts=0;
    for (Py_ssize_t i=0;i<count;++i) {
        auto pool=PyTuple_GET_ITEM(groups,i);
        auto stall=PyTuple_GET_ITEM(stalls,i);
        if (!PyTuple_Check(pool) || !PyTuple_Check(stall) || PyTuple_GET_SIZE(stall)!=2)
            return invalid("invalid island");
        auto n=PyTuple_GET_SIZE(pool);
        if (!n || n>INT_MAX) return invalid("invalid island size");
        std::vector<int> order,elite;
        for (int k=0;k<n;++k) {
            auto id=PyDict_GetItemWithError(index.get(),PyTuple_GET_ITEM(pool,k));
            if (!id) return invalid("missing fitness");
            int j=int(PyLong_AsLong(id));
            if (seen[j]!=i) { seen[j]=i; order.push_back(j); }
        }
        std::stable_sort(order.begin(),order.end(),[&](int a,int b){return scores[a]>scores[b];});
        const bool explore=i>=(count+1)/2;
        auto best=PyTuple_GET_ITEM(stall,0);
        long last=PyLong_AsLong(PyTuple_GET_ITEM(stall,1));
        if (PyErr_Occurred()) return nullptr;
        if (scores[order.front()]>PyFloat_AsDouble(best)) {
            best=score(order.front());
            last=gen;
        }
        if (PyErr_Occurred()) return nullptr;
        const bool restart=explore && (long long)gen-last>=3;
        Ref update(restart ? Py_BuildValue("(di)",-HUGE_VAL,gen) : Py_BuildValue("(Ol)",best,last));
        if (!update || PyList_Append(updates.get(),update.get())<0) return nullptr;
        if (restart) {
            ++restarts;
            elite.push_back(order.front());
        } else {
            std::unordered_map<double,int> buckets;
            for (int j:order) {
                Ref rounded(PyObject_CallMethod(score(j),"__round__","i",4));
                if (!rounded) return nullptr;
                double value=PyFloat_AsDouble(rounded.get());
                if (PyErr_Occurred()) return nullptr;
                if (++buckets[value]<=2) elite.push_back(j);
                if (int(elite.size())>=std::max(2,int(n)/4)) break;
            }
            if (!explore && gen%2==0 && std::find(elite.begin(),elite.end(),champion)==elite.end()) {
                elite.push_back(champion);
                ++migrations;
            }
        }
        Ref children(PyList_New(0));
        if (!children) return nullptr;
        for (int j:elite) if (PyList_Append(children.get(),key(j))<0) return nullptr;
        Draw draw{PyTuple_GET_ITEM(rngs,i)};
        int m=int(elite.size());
        while (PyList_GET_SIZE(children.get())<n) {
            int p=int(m*std::pow(draw.unit(),2.0));
            std::memcpy(child.data(),PyBytes_AS_STRING(key(elite[p])),width);
            if (m>1 && draw.chance(.3)) {
                int q=draw.below(m-1);
                if (q>=p) ++q;
                // Random.sample(range(frames+1),2) switches from pool to rejection at 22.
                int a=draw.below(frames+1),b;
                if (frames<21) {
                    b=draw.below(frames);
                    if (b==a) b=frames;
                } else {
                    do { b=draw.below(frames+1); } while (a==b && !draw.failed);
                }
                if (a>b) std::swap(a,b);
                std::memcpy(child.data()+4*a,PyBytes_AS_STRING(key(elite[q]))+16*a,16*(b-a));
                ++cross;
            }
            mutate_data(child.data(),frames,draw,explore);
            if (restart) mutate_data(child.data(),frames,draw,true);
            if (draw.failed) return nullptr;
            Ref data(PyBytes_FromStringAndSize(reinterpret_cast<char *>(child.data()),width));
            if (!data || PyList_Append(children.get(),data.get())<0) return nullptr;
        }
        if (PyList_Append(result.get(),children.get())<0) return nullptr;
    }
    return Py_BuildValue("OOLLL",result.get(),updates.get(),cross,migrations,restarts);
} catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
}

PyMethodDef methods[]={{"breed",breed,METH_VARARGS,"Breed one generation of islands."},
                       {"mutate",mutate,METH_VARARGS,"Mutate one owned input buffer."},
                       {nullptr,nullptr,0,nullptr}};
PyModuleDef module={PyModuleDef_HEAD_INIT,"_search_native",nullptr,-1,methods,
                    nullptr,nullptr,nullptr,nullptr};
}
PyMODINIT_FUNC PyInit__search_native() { return PyModule_Create(&module); }

