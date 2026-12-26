    // Per-process, outside the snapshotted heap. Only the two pure spline
    // outputs are reusable. The caller still advances all simulation state.
    struct Entry {
        const RailSplineTransition *segment = nullptr;
        unsigned parameter;
        bool forward;
        float points[12];
        EGG::Vector3f position, tangent;
    };
    static Entry table[8192];
    const unsigned bits = __builtin_bit_cast(unsigned,t);
    const auto index = (bits * 2654435761u ^ unsigned(reinterpret_cast<uintptr_t>(&transition) >> 4) * 2246822519u) >> 19;
    auto &entry = table[index];
    static_assert(sizeof(EGG::Vector3f)==12);
    auto same = [](const float *saved, const EGG::Vector3f &point) {
        return __builtin_memcmp(saved,&point,12)==0;
    };
    if (entry.segment==&transition && entry.parameter==bits && entry.forward==m_forward &&
            same(entry.points,transition.m_p0) && same(entry.points+3,transition.m_p1) &&
            same(entry.points+6,transition.m_p2) && same(entry.points+9,transition.m_p3)) {
        ++railHits;
        pos=entry.position;
        dir=entry.tangent;
        return;
    }
    ++railMisses;
    pos = CalcCubicBezierPos(t, transition);
    dir = calcCubicBezierTangentDir(t, transition);
    entry.segment=&transition;
    entry.parameter=bits;
    entry.forward=m_forward;
    __builtin_memcpy(entry.points,&transition.m_p0,12);
    __builtin_memcpy(entry.points+3,&transition.m_p1,12);
    __builtin_memcpy(entry.points+6,&transition.m_p2,12);
    __builtin_memcpy(entry.points+9,&transition.m_p3,12);
    entry.position=pos;
    entry.tangent=dir;
