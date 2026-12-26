// ksw: Kinoko search worker. One race per process on Kinoko's KHostSystem, driven by cpu_engine.py. Many workers
// share race snapshots, inputs, jobs and result rows through named shared memory.
//
// Why this works across processes: the game heap is allocated at a FIXED address, and every worker runs the same
// executable and the same deterministic start-up, so heap contents saved by one worker are valid in every other
// one. The driver checks this with the heap hash each worker prints after init.
//
// A snapshot is not the whole heap. A race only ever writes a few dozen of the heap's ~2,400 pages (measured: 13
// pages over a whole Luigi Circuit race); everything else is course data that never changes. Windows write watch
// tells the worker which pages were written, and those pages form one shared, append-only list (the "page set").
// A snapshot is the statics below plus the contents of the pages in that set. A page that joins the set later is,
// in every older snapshot, still as it was at frame 0, so older snapshots stay valid.
//
// Build: worker/build.py (needs -fno-access-control: the statics below are private in Kinoko). The list of statics
// in Snap must match Kinoko's Host::Context; KINOKO_COMMIT names the Kinoko commit it was written against.
// Windows only (VirtualAlloc write watch, named file mappings).

#include <abstract/g3d/AnmObj.hh>

#include <egg/core/Archive.hh>
#include <egg/core/ExpHeap.hh>
#include <egg/core/SceneManager.hh>

#include <game/field/BoxColManager.hh>
#include <game/field/CollisionDirector.hh>
#include <game/field/CourseColMgr.hh>
#include <game/field/ObjectCollisionBase.hh>
#include <game/field/ObjectDirector.hh>
#include <game/field/ObjectDrivableDirector.hh>
#include <game/field/RailManager.hh>
#include <game/field/jugem/JugemDirector.hh>
#include <game/field/obj/ObjectBasabasa.hh>
#include <game/field/obj/ObjectFlamePoleFoot.hh>

#include <game/item/ItemDirector.hh>
#include <game/item/ItemInventory.hh>

#include <game/kart/KartMove.hh>
#include <game/kart/KartObject.hh>
#include <game/kart/KartObjectManager.hh>
#include <game/kart/KartObjectProxy.hh>
#include <game/kart/KartParamFileManager.hh>
#include <game/kart/KartPhysics.hh>
#include <game/kart/CollisionGroup.hh>

#include <game/render/KartCamera.hh>

#include <game/system/CourseMap.hh>
#include <game/system/KPadDirector.hh>
#include <game/system/RaceConfig.hh>
#include <game/system/RaceManager.hh>
#include <game/system/ResourceManager.hh>

#include <host/Context.hh>
#include <host/KHostSystem.hh>
#include <host/SceneCreatorDynamic.hh>

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <immintrin.h>

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

using namespace Kinoko;

// ---------------------------------------------------------------------------------------------------------------
// Layout shared with cpu_engine.py
// ---------------------------------------------------------------------------------------------------------------

static constexpr int ROW = 20; // doubles per result row, see writeRow()
static constexpr size_t PAGE = 4096;
static u8 *const HEAP_BASE = reinterpret_cast<u8 *>(0x300000000000ull);

struct Job {
    s32 parent;  // snapshot slot to start from, -1 = the race at frame 0
    s32 dest;    // snapshot slot to save the final state in, -1 = none
    s32 frames;  // frames to run
    s32 inOfs;   // first input (in frames) in the input mapping
    s32 rowOfs;  // first row in the row mapping
    s32 rowMode; // 0 = a row after every frame, 1 = one row after the last frame
    // The driving policy. Frames before `seg` follow segPolicy, the rest (the lookahead) laPolicy: 0 = play the
    // given inputs, 1 = the policy chooses (and its choice is written back over the given inputs).
    s32 seg;
    s32 segPolicy;
    s32 laPolicy;
    s32 hold;   // segment only: for the first `hold` frames the stick is forced to `stick`
    f32 temp;   // segment only: <= 0 = most likely input, else sampled at this temperature
    f32 stick;
    u32 seed;   // for the sampling
    s32 probe;  // 2 = checkpoint events in columns 18/19. 1 = also write the wall distances of the final state into its row (columns 18, 19)
};

static constexpr int MAX_PAGES = 4096; // 16 MiB heap / 4 KiB

struct Control {
    volatile LONG64 next; // next job index to hand out
    s64 njobs;
    s64 batch; // jobs taken per grab
    volatile LONG64 pageLock;  // spin lock for appending to the page set
    volatile LONG64 pageCount; // pages in the set (written after the entry, so readers see a valid prefix)
    s64 pad[3];
    u16 pages[MAX_PAGES]; // the page set: heap page numbers, in the order they were first written
};

/// Every static the game keeps outside its heap (the same list as Kinoko's Host::Context, minus the init callback,
/// which never changes during a race and is the same in every worker).
struct Snap {
    u64 pageCount; // pages of the set this snapshot holds; any later page of the set is as at frame 0
    Abstract::Memory::MEMList rootList, archiveList, heapList;
    EGG::Heap *currentHeap, *heapForCreateScene;
    u16 heapOptionFlg;
    Field::BoxColManager *boxColMgr;
    Field::CollisionDirector *colDir;
    Field::CourseColMgr *courseColMgr;
    Field::JugemDirector *jugemDir;
    Field::ObjectDirector *objDir;
    Field::ObjectDrivableDirector *objDrivableDir;
    Field::RailManager *railMgr;
    Item::ItemDirector *itemDir;
    Kart::KartObjectManager *kartObjMgr;
    Kart::KartParamFileManager *paramFileMgr;
    System::CourseMap *courseMap;
    System::KPadDirector *padDir;
    System::RaceConfig *raceConfig;
    System::RaceManager *raceMgr;
    System::ResourceManager *resMgr;
    Render::KartCamera *kartCamera;
    Abstract::g3d::ResAnmChr *thunderUp, *thunderDown, *pressUp;
    f32 frameCtrlBaseUpdateRate;
    std::array<std::array<f32, 4>, 4> dotProductCache;
    f32 wanwanMaxPitch, basabasaX, basabasaY;
    u32 flamePoleCount;
    u8 proxyList[sizeof(alloc_list<Kart::KartObjectProxy *>)];
    Host::SceneCreatorDynamic *hostSceneCreator;
    EGG::SceneManager *hostSceneMgr;
};
static constexpr size_t SNAP_BYTES = 1024; // room reserved per slot for a Snap
static_assert(sizeof(Snap) <= SNAP_BYTES);

static void saveSnap(Snap &s) {
    s.rootList = Abstract::Memory::MEMiHeapHead::s_rootList;
    s.archiveList = EGG::Archive::s_archiveList;
    s.heapList = EGG::Heap::s_heapList;
    s.currentHeap = EGG::Heap::s_currentHeap;
    s.heapForCreateScene = EGG::SceneManager::s_heapForCreateScene;
    s.heapOptionFlg = EGG::SceneManager::s_heapOptionFlg;
    s.boxColMgr = Field::BoxColManager::s_instance;
    s.colDir = Field::CollisionDirector::s_instance;
    s.courseColMgr = Field::CourseColMgr::s_instance;
    s.jugemDir = Field::JugemDirector::s_instance;
    s.objDir = Field::ObjectDirector::s_instance;
    s.objDrivableDir = Field::ObjectDrivableDirector::s_instance;
    s.railMgr = Field::RailManager::s_instance;
    s.itemDir = Item::ItemDirector::s_instance;
    s.kartObjMgr = Kart::KartObjectManager::s_instance;
    s.paramFileMgr = Kart::KartParamFileManager::s_instance;
    s.courseMap = System::CourseMap::s_instance;
    s.padDir = System::KPadDirector::s_instance;
    s.raceConfig = System::RaceConfig::s_instance;
    s.raceMgr = System::RaceManager::s_instance;
    s.resMgr = System::ResourceManager::s_instance;
    s.kartCamera = Render::KartCamera::s_instance;
    s.thunderUp = Kart::KartObjectManager::s_thunderScaleUpAnmChr;
    s.thunderDown = Kart::KartObjectManager::s_thunderScaleDownAnmChr;
    s.pressUp = Kart::KartObjectManager::s_pressScaleUpAnmChr;
    s.frameCtrlBaseUpdateRate = Abstract::g3d::FrameCtrl::s_baseUpdateRate;
    s.dotProductCache = Field::ObjectCollisionBase::s_dotProductCache;
    s.wanwanMaxPitch = Field::ObjectDirector::s_wanwanMaxPitch;
    s.basabasaX = Field::ObjectBasabasa::s_initialXRange;
    s.basabasaY = Field::ObjectBasabasa::s_initialYRange;
    s.flamePoleCount = Field::ObjectFlamePoleFoot::s_flamePoleCount;
    memcpy(s.proxyList, static_cast<const void *>(&Kart::KartObjectProxy::ProxyList()), sizeof(s.proxyList));
    s.hostSceneCreator = KHostSystem::Instance()->m_sceneCreator;
    s.hostSceneMgr = KHostSystem::Instance()->m_sceneMgr;
}

static void loadSnap(const Snap &s) {
    Abstract::Memory::MEMiHeapHead::s_rootList = s.rootList;
    EGG::Archive::s_archiveList = s.archiveList;
    EGG::Heap::s_heapList = s.heapList;
    EGG::Heap::s_currentHeap = s.currentHeap;
    EGG::SceneManager::s_heapForCreateScene = s.heapForCreateScene;
    EGG::SceneManager::s_heapOptionFlg = s.heapOptionFlg;
    Field::BoxColManager::s_instance = s.boxColMgr;
    Field::CollisionDirector::s_instance = s.colDir;
    Field::CourseColMgr::s_instance = s.courseColMgr;
    Field::JugemDirector::s_instance = s.jugemDir;
    Field::ObjectDirector::s_instance = s.objDir;
    Field::ObjectDrivableDirector::s_instance = s.objDrivableDir;
    Field::RailManager::s_instance = s.railMgr;
    Item::ItemDirector::s_instance = s.itemDir;
    Kart::KartObjectManager::s_instance = s.kartObjMgr;
    Kart::KartParamFileManager::s_instance = s.paramFileMgr;
    System::CourseMap::s_instance = s.courseMap;
    System::KPadDirector::s_instance = s.padDir;
    System::RaceConfig::s_instance = s.raceConfig;
    System::RaceManager::s_instance = s.raceMgr;
    System::ResourceManager::s_instance = s.resMgr;
    Render::KartCamera::s_instance = s.kartCamera;
    Kart::KartObjectManager::s_thunderScaleUpAnmChr = s.thunderUp;
    Kart::KartObjectManager::s_thunderScaleDownAnmChr = s.thunderDown;
    Kart::KartObjectManager::s_pressScaleUpAnmChr = s.pressUp;
    Abstract::g3d::FrameCtrl::s_baseUpdateRate = s.frameCtrlBaseUpdateRate;
    Field::ObjectCollisionBase::s_dotProductCache = s.dotProductCache;
    Field::ObjectDirector::s_wanwanMaxPitch = s.wanwanMaxPitch;
    Field::ObjectBasabasa::s_initialXRange = s.basabasaX;
    Field::ObjectBasabasa::s_initialYRange = s.basabasaY;
    Field::ObjectFlamePoleFoot::s_flamePoleCount = s.flamePoleCount;
    memcpy(static_cast<void *>(&Kart::KartObjectProxy::ProxyList()), s.proxyList, sizeof(s.proxyList));
    KHostSystem::Instance()->m_sceneCreator = s.hostSceneCreator;
    KHostSystem::Instance()->m_sceneMgr = s.hostSceneMgr;
}

// ---------------------------------------------------------------------------------------------------------------
// Worker state
// ---------------------------------------------------------------------------------------------------------------

static KHostSystem *g_sys;
static size_t g_used;       // bytes of the heap in use after init (page rounded): the write-watched range
static u8 *g_tmplHeap;      // private copy of the heap at frame 0
static Snap g_tmplSnap;
static u8 *g_states;        // shared snapshot slots
static size_t g_slotPages;  // page capacity of a slot
static size_t g_stride;
static Control *g_ctl;
static Job *g_jobs;
static s32 *g_inputs;       // 4 x int32 per frame: buttons, stickX bits, stickY bits, trick
static double *g_rows;
static void *g_dirty[MAX_PAGES];
static u8 g_inSet[MAX_PAGES]; // local view of the page set
static s64 g_setSeen;         // how much of the shared list g_inSet reflects
static u64 g_frames, g_loads, g_pagesCopied;

static void *mapShared(const char *name) {
    HANDLE h = OpenFileMappingA(FILE_MAP_ALL_ACCESS, FALSE, name);
    if (!h) {
        fprintf(stderr, "ksw: cannot open shared memory %s (error %lu)\n", name, GetLastError());
        exit(3);
    }
    void *p = MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, 0);
    if (!p) {
        fprintf(stderr, "ksw: cannot map shared memory %s (error %lu)\n", name, GetLastError());
        exit(3);
    }
    return p;
}

static void syncSet() {
    s64 n = g_ctl->pageCount;
    for (; g_setSeen < n; ++g_setSeen) {
        g_inSet[g_ctl->pages[g_setSeen]] = 1;
    }
}

/// Adds every page written since the last call to the shared page set. Call before any load or save.
static void noteWrites() {
    ULONG_PTR count = MAX_PAGES;
    DWORD gran = 0;
    if (GetWriteWatch(WRITE_WATCH_FLAG_RESET, HEAP_BASE, g_used, g_dirty, &count, &gran) != 0) {
        fprintf(stderr, "ksw: GetWriteWatch failed (error %lu)\n", GetLastError());
        exit(4);
    }
    syncSet();
    for (size_t i = 0; i < count; ++i) {
        u16 page = static_cast<u16>(static_cast<size_t>(static_cast<u8 *>(g_dirty[i]) - HEAP_BASE) / PAGE);
        if (g_inSet[page]) {
            continue;
        }
        while (InterlockedCompareExchange64(&g_ctl->pageLock, 1, 0) != 0) {
            YieldProcessor();
        }
        syncSet(); // another worker may have added it meanwhile
        if (!g_inSet[page]) {
            s64 n = g_ctl->pageCount;
            g_ctl->pages[n] = page;
            MemoryBarrier();
            g_ctl->pageCount = n + 1;
            syncSet();
        }
        InterlockedExchange64(&g_ctl->pageLock, 0);
    }
}

static Snap *slotSnap(int slot) {
    return reinterpret_cast<Snap *>(g_states + static_cast<size_t>(slot) * g_stride);
}

static void loadState(int slot) {
    noteWrites();
    const s64 n = g_setSeen;
    if (slot < 0) {
        for (s64 i = 0; i < n; ++i) {
            size_t ofs = static_cast<size_t>(g_ctl->pages[i]) * PAGE;
            memcpy(HEAP_BASE + ofs, g_tmplHeap + ofs, PAGE);
        }
        loadSnap(g_tmplSnap);
    } else {
        const Snap *snap = slotSnap(slot);
        const u8 *data = reinterpret_cast<const u8 *>(snap) + SNAP_BYTES;
        const s64 have = static_cast<s64>(snap->pageCount);
        for (s64 i = 0; i < n; ++i) {
            size_t ofs = static_cast<size_t>(g_ctl->pages[i]) * PAGE;
            memcpy(HEAP_BASE + ofs, i < have ? data + static_cast<size_t>(i) * PAGE : g_tmplHeap + ofs, PAGE);
        }
        loadSnap(*snap);
    }
    ++g_loads;
    g_pagesCopied += static_cast<u64>(n);
}

static bool saveState(int slot) {
    noteWrites();
    const s64 n = g_setSeen;
    if (static_cast<size_t>(n) > g_slotPages) {
        return false;
    }
    Snap *snap = slotSnap(slot);
    u8 *data = reinterpret_cast<u8 *>(snap) + SNAP_BYTES;
    saveSnap(*snap);
    snap->pageCount = static_cast<u64>(n);
    for (s64 i = 0; i < n; ++i) {
        memcpy(data + static_cast<size_t>(i) * PAGE, HEAP_BASE + static_cast<size_t>(g_ctl->pages[i]) * PAGE, PAGE);
    }
    return true;
}

/// The `flags` column of a result row: one bit per kart status the search looks at.
static u32 stateFlags(Kart::KartObject *object, const Kart::KartMove *move) {
    const auto &status = object->status();
    using Kart::eStatus;
    u32 flags = 0;
    auto set = [&](u32 bit, bool on) { flags |= on ? bit : 0; };
    set(1 << 0, status.onBit(eStatus::Accelerate));
    set(1 << 1, status.onBit(eStatus::Brake));
    set(1 << 2, status.onBit(eStatus::TouchingGround));
    set(1 << 3, status.onBit(eStatus::Hop));
    set(1 << 4, status.onBit(eStatus::DriftManual, eStatus::DriftAuto));
    set(1 << 5, status.onBit(eStatus::Boost));
    set(1 << 6, status.onBit(eStatus::MushroomBoost));
    set(1 << 7, status.onBit(eStatus::Wheelie));
    set(1 << 8, status.onBit(eStatus::InATrick, eStatus::ZipperTrick));
    set(1 << 9, status.onBit(eStatus::AirtimeOver20));
    set(1 << 10, status.onBit(eStatus::WallCollision));
    set(1 << 11, status.onBit(eStatus::JumpPad));
    set(1 << 12, status.onBit(eStatus::ZipperBoost, eStatus::HalfPipeRamp));
    set(1 << 13, status.onBit(eStatus::InCannon));
    set(1 << 14, status.onBit(eStatus::BeforeRespawn, eStatus::InRespawn));
    set(1 << 15, status.onBit(eStatus::Burnout));
    set(1 << 16, status.onBit(eStatus::LargeFlipHit, eStatus::Shocked, eStatus::Crushed));
    set(1 << 17, move->m_flags.onBit(Kart::KartMove::eFlags::SsmtCharged));
    return flags;
}

/// The state columns the search reads (COLS in cpu_engine.py).
static void writeRow(double *b) {
    const auto *race = System::RaceManager::Instance();
    auto *object = Kart::KartObjectManager::Instance()->object(0);
    const auto *move = object->move();
    const auto &player = race->player();
    // the timer column: 0 before the race starts, the running timer during it, the finish time after it
    System::Timer t;
    t.min = 0;
    t.sec = 0;
    t.mil = 0;
    if (race->stage() >= System::RaceManager::Stage::FinishGlobal) {
        t = player.raceTimer();
    } else if (race->stage() == System::RaceManager::Stage::Race && race->timerManager().m_frameCounter > 0) {
        t = race->timerManager().currentTimer();
    }

    u32 flags = stateFlags(object, move);

    const auto &pos = object->pos();
    const auto &rot = object->fullRot();
    int mushrooms = 0;
    if (auto *items = Item::ItemDirector::Instance()) {
        mushrooms = items->itemInventory(0).currentCount();
    }

    b[0] = static_cast<double>(race->stage());
    b[1] = static_cast<double>(static_cast<int>(t.min) * 60000 + static_cast<int>(t.sec) * 1000 + static_cast<int>(t.mil));
    b[2] = static_cast<double>(pos.x);
    b[3] = static_cast<double>(pos.y);
    b[4] = static_cast<double>(pos.z);
    b[5] = static_cast<double>(rot.v.x);
    b[6] = static_cast<double>(rot.v.y);
    b[7] = static_cast<double>(rot.v.z);
    b[8] = static_cast<double>(rot.w);
    b[9] = static_cast<double>(move->speed());
    b[10] = static_cast<double>(static_cast<int>(move->driftState()));
    b[11] = static_cast<double>(move->mtCharge());
    b[12] = static_cast<double>(move->hopStickX());
    b[13] = static_cast<double>(flags);
    b[14] = static_cast<double>(player.raceCompletion());
    b[15] = static_cast<double>(mushrooms);
    b[16] = static_cast<double>(move->smtCharge());
    b[17] = static_cast<double>(race->timer());
    b[18] = 0.0;
    b[19] = 0.0;
}

// ---------------------------------------------------------------------------------------------------------------
// The optional driving policy: features of the state -> 2-hidden-layer MLP -> an input per frame
// ---------------------------------------------------------------------------------------------------------------

static constexpr int PATH_LOOKAHEAD = 12; // checkpoints ahead in the features
static constexpr int FEATURES = 47 + PATH_LOOKAHEAD * 7;
static constexpr double PATH_SCALE = 3000.0;

struct PolicyHeader {
    s32 nIn, hidden, nOut, kx, ky, kt, kb, pad;
    s32 bitIds[16];
    // then, as f32: mean[nIn] std[nIn] stickX[kx] stickY[ky] trick[kt] W0[nIn*h] b0[h] W1[h*h] b1[h] W2[h*nOut] b2[nOut]
};

static const PolicyHeader *g_pol;
static const f32 *g_mean, *g_std, *g_stickX, *g_stickY, *g_trickVals, *g_w0, *g_b0, *g_w1, *g_b1, *g_w2, *g_b2;

/// The policy's inputs for the current state. A policy file must have been trained on these, in this order.
static void features(f32 *out) {
    const auto *race = System::RaceManager::Instance();
    auto *object = Kart::KartObjectManager::Instance()->object(0);
    const auto *move = object->move();
    const auto &player = race->player();
    const auto &pos = object->pos();
    const auto &rot = object->fullRot();
    const auto &evf = object->extVel();
    const auto &ivf = object->intVel();
    const double u[3] = {rot.v.x, rot.v.y, rot.v.z}, w = rot.w;
    const double uu = u[0] * u[0] + u[1] * u[1] + u[2] * u[2];
    const double K[3][3] = {{0, -u[2], u[1]}, {u[2], 0, -u[0]}, {-u[1], u[0], 0}};
    double R[3][3];
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j) {
            R[i][j] = (i == j ? 1.0 : 0.0) + 2.0 * w * K[i][j] + 2.0 * (u[i] * u[j] - (i == j ? uu : 0.0));
        }
    }
    double f[FEATURES];
    int n = 0;
    for (int c : {2, 1, 0}) { // forward, up, right = columns 2, 1, 0
        for (int i = 0; i < 3; ++i) {
            f[n++] = R[i][c];
        }
    }
    const double ev[3] = {evf.x, evf.y, evf.z};
    for (int j = 0; j < 3; ++j) {
        f[n++] = R[0][j] * ev[0] + R[1][j] * ev[1] + R[2][j] * ev[2]; // the velocity in the kart's frame
    }
    f[n++] = ivf.x;
    f[n++] = ivf.y;
    f[n++] = ivf.z;
    f[n++] = move->speed();
    f[n++] = move->speedRatio();
    f[n++] = static_cast<double>(move->mtCharge());
    f[n++] = static_cast<double>(move->hopStickX());
    f[n++] = move->kclSpeedFactor();
    int drift = static_cast<int>(move->driftState());
    drift = drift < 0 ? 0 : drift > 2 ? 2 : drift;
    for (int i = 0; i < 3; ++i) {
        f[n++] = drift == i ? 1.0 : 0.0;
    }
    const u32 flags = stateFlags(object, move);
    for (int i = 0; i < 18; ++i) {
        f[n++] = (flags >> i) & 1 ? 1.0 : 0.0;
    }
    int mushrooms = 0;
    if (auto *items = Item::ItemDirector::Instance()) {
        mushrooms = items->itemInventory(0).currentCount();
    }
    f[n++] = mushrooms;
    f[n++] = static_cast<double>(pos.x) * (1 / 30000.0);
    f[n++] = static_cast<double>(pos.y) * (1 / 5000.0);
    f[n++] = static_cast<double>(pos.z) * (1 / 30000.0);
    const double comp = player.raceCompletion();
    f[n++] = comp - floor(comp);
    f[n++] = static_cast<double>(player.maxLap());

    // the road ahead: the next checkpoints' midpoint / left / right, seen from the kart
    double fx = R[0][2], fz = R[2][2], rx = R[0][0], rz = R[2][0];
    double fl = sqrt(fx * fx + fz * fz), rl = sqrt(rx * rx + rz * rz);
    fl = fl > 1e-6 ? fl : 1e-6;
    rl = rl > 1e-6 ? rl : 1e-6;
    fx /= fl;
    fz /= fl;
    rx /= rl;
    rz /= rl;
    auto *map = System::CourseMap::Instance();
    System::MapdataCheckPoint *cp = map ? map->getCheckPoint(player.checkpointId()) : nullptr;
    System::MapdataCheckPoint *last = cp;
    for (int i = 0; i < PATH_LOOKAHEAD; ++i) {
        if (cp) {
            last = cp;
        }
        double pts[3][2] = {{0, 0}, {0, 0}, {0, 0}};
        if (last) {
            pts[0][0] = last->m_midpoint.x;
            pts[0][1] = last->m_midpoint.y;
            pts[1][0] = last->m_left.x;
            pts[1][1] = last->m_left.y;
            pts[2][0] = last->m_right.x;
            pts[2][1] = last->m_right.y;
        }
        double lat[3], ahead[3];
        for (int k = 0; k < 3; ++k) {
            const double dx = pts[k][0] - static_cast<double>(pos.x), dz = pts[k][1] - static_cast<double>(pos.z);
            lat[k] = (dx * rx + dz * rz) / PATH_SCALE;
            ahead[k] = (dx * fx + dz * fz) / PATH_SCALE;
        }
        f[n++] = lat[0];
        f[n++] = ahead[0];
        f[n++] = atan2(lat[0], ahead[0]);
        f[n++] = lat[1];
        f[n++] = ahead[1];
        f[n++] = lat[2];
        f[n++] = ahead[2];
        cp = (cp && cp->nextCount()) ? cp->nextPoint(0) : nullptr;
    }
    for (int i = 0; i < FEATURES; ++i) {
        out[i] = static_cast<f32>(f[i]);
    }
}

/// out = x @ W + b, optional ReLU. Inputs that are exactly 0 (half of a ReLU layer's outputs) are skipped.
__attribute__((target("avx2,fma"))) static void dense(const f32 *x, const f32 *W, const f32 *b, f32 *out, int k,
        int m, bool relu) {
    for (int j = 0; j < m; ++j) {
        out[j] = b[j];
    }
    for (int i = 0; i < k; ++i) {
        const f32 xi = x[i];
        if (xi == 0.0f) {
            continue;
        }
        const f32 *w = W + static_cast<size_t>(i) * m;
        for (int j = 0; j < m; ++j) {
            out[j] += xi * w[j];
        }
    }
    if (relu) {
        for (int j = 0; j < m; ++j) {
            out[j] = out[j] < 0.0f ? 0.0f : out[j];
        }
    }
}

static u64 g_rngState;

/// Uniform in [0, 1)
static f32 uniform() {
    g_rngState ^= g_rngState >> 12;
    g_rngState ^= g_rngState << 25;
    g_rngState ^= g_rngState >> 27;
    return static_cast<f32>((g_rngState * 2685821657736338717ull) >> 40) * (1.0f / 16777216.0f);
}

/// One head: the most likely class, or (temp > 0) a class sampled from softmax(logits) ^ (1 / temp).
static int pickClass(const f32 *lg, int n, f32 temp) {
    int best = 0;
    for (int i = 1; i < n; ++i) {
        if (lg[i] > lg[best]) {
            best = i;
        }
    }
    if (temp <= 0.0f) {
        return best;
    }
    const f32 inv = 1.0f / (temp > 1e-3f ? temp : 1e-3f);
    f32 q[64], sum = 0.0f;
    for (int i = 0; i < n; ++i) {
        q[i] = expf((lg[i] - lg[best]) * inv); // softmax(lg) ^ inv, up to a constant factor
        sum += q[i];
    }
    const f32 target = uniform() * sum;
    f32 acc = 0.0f;
    for (int i = 0; i < n; ++i) {
        acc += q[i];
        if (!(acc < target)) {
            return i;
        }
    }
    return n - 1;
}

/// The policy's input for the current state, in the input layout (buttons, stickX bits, stickY bits, trick).
static void policyAct(s32 *in, f32 temp) {
    f32 x[FEATURES], h0[1024], h1[1024], lg[256];
    features(x);
    for (int i = 0; i < FEATURES; ++i) {
        x[i] = (x[i] - g_mean[i]) / g_std[i];
    }
    const int h = g_pol->hidden;
    dense(x, g_w0, g_b0, h0, FEATURES, h, true);
    dense(h0, g_w1, g_b1, h1, h, h, true);
    dense(h1, g_w2, g_b2, lg, h, g_pol->nOut, false);
    const int kx = g_pol->kx, ky = g_pol->ky, kt = g_pol->kt, kb = g_pol->kb;
    const int ix = pickClass(lg, kx, temp);
    const int iy = pickClass(lg + kx, ky, temp);
    const int it = pickClass(lg + kx + ky, kt, temp);
    s32 buttons = 0;
    for (int j = 0; j < kb; ++j) {
        f32 z = lg[kx + ky + kt + j];
        z = z < -30.0f ? -30.0f : z > 30.0f ? 30.0f : z;
        const f32 pb = 1.0f / (1.0f + expf(-z));
        const bool on = temp <= 0.0f ? pb > 0.5f : uniform() < pb;
        buttons |= on ? 1 << g_pol->bitIds[j] : 0;
    }
    const f32 sx = static_cast<f32>(rint(static_cast<double>(g_stickX[ix]) * 7) / 7);
    const f32 sy = static_cast<f32>(rint(static_cast<double>(g_stickY[iy]) * 7) / 7);
    in[0] = buttons;
    memcpy(&in[1], &sx, 4);
    memcpy(&in[2], &sy, 4);
    in[3] = static_cast<s32>(g_trickVals[it]);
}

/// Wall proximity of the current state: the smallest extra hitbox radius, in units, at
/// which a kart hitbox overlaps a driver wall by the game's own collision test. out[0] = visible walls, out[1] =
/// invisible walls; 0 = touching, 300 = none within 240. Read-only for the race.
static void probeWalls(double *out) {
    static const f32 margins[] = {0.0f, 25.0f, 50.0f, 80.0f, 120.0f, 170.0f, 240.0f};
    // Wall | Wall2 | PlayerWall | SpecialWall, and InvisibleWall | InvisibleWall2
    const Field::KCLTypeMask masks[2] = {Field::KCLTypeMask(0x40109000u), Field::KCLTypeMask(0x80002000u)};
    f32 best[2] = {300.0f, 300.0f};
    auto *kart = Kart::KartObjectManager::Instance()->object(0);
    auto *group = kart->physics()->hitboxGroup();
    auto *mgr = Field::CourseColMgr::Instance();
    for (u16 h = 0; h < group->hitboxCount(); ++h) {
        auto &hb = group->hitbox(h);
        for (int k = 0; k < 2; ++k) {
            for (f32 m : margins) {
                if (m >= best[k]) {
                    break;
                }
                Field::KCLTypeMask maskOut;
                if (mgr->checkSphereFull(1.0f, hb.radius() + m, nullptr, hb.worldPos(), hb.worldPos(), masks[k], nullptr,
                            &maskOut)) {
                    best[k] = m;
                    break;
                }
            }
        }
    }
    out[0] = best[0];
    out[1] = best[1];
}

static void stepFrame(const s32 *in) {
    f32 sx, sy;
    memcpy(&sx, &in[1], 4);
    memcpy(&sy, &in[2], 4);
    (void)g_sys->setInputs(static_cast<u16>(in[0]), sx, sy, static_cast<System::Trick>(in[3]));
    g_sys->calc();
}

static bool g_slotOverflow;

static void runJob(const Job &j) {
    loadState(j.parent);
    s32 *in = g_inputs + static_cast<size_t>(j.inOfs) * 4;
    double *rows = g_rows + static_cast<size_t>(j.rowOfs) * ROW;
    g_rngState = (static_cast<u64>(j.seed) << 1 | 1) * 0x9E3779B97F4A7C15ull;
    double exactMs = 0.0;
    for (int f = 0; f < j.frames; ++f) {
        if (g_pol && (f < j.seg ? j.segPolicy : j.laPolicy)) {
            policyAct(in + f * 4, f < j.seg ? j.temp : 0.0f);
            if (f < j.seg && f < j.hold) {
                memcpy(&in[f * 4 + 1], &j.stick, 4);
            }
        }
        // RaceManager runs before the kart. Capture the positions it will
        // use even on frame zero of a job loaded from a snapshot.
        const auto *race = System::RaceManager::Instance();
        const bool racing = race->stage() == System::RaceManager::Stage::Race;
        const auto *kart = Kart::KartObjectManager::Instance()->object(0);
        const auto prev = kart->prevPos();
        const auto pos = kart->pos();
        const auto priorId = race->player().checkpointId();
        const auto priorLap = race->player().currentLap();
        stepFrame(in + f * 4);
        if (racing && race->stage() >= System::RaceManager::Stage::FinishGlobal) {
            const auto &player = race->player();
            const auto &timer = player.raceTimer();
            const auto *map = System::CourseMap::Instance();
            const auto id = player.checkpointId();
            const int ms = timer.min * 60000 + timer.sec * 1000 + timer.mil;
            const int k = map->getCheckPointEntryOffsetMs(id, pos, prev);
            const float offset = map->getCheckPointEntryOffsetExact(id, pos, prev);
            // Keep the real integer clock. Do not extrapolate across side entries.
            exactMs = (offset > 0.f && offset <= 1000.f/59.94f && offset >= k-1 && offset <= k)
                    ? double(ms-k) + double(offset) : double(ms);
        }
        if (j.rowMode == 0) {
            auto *out = rows + static_cast<size_t>(f) * ROW;
            writeRow(out);
            if (exactMs) out[19] = exactMs;
            // Recovery requests event rows instead of wall probes. Retain the 20-column Beam ABI.
            if (j.probe == 2 && racing && !exactMs) {
                const auto &player = race->player();
                const auto id = player.checkpointId();
                const int lap = player.currentLap();
                if (priorId != id && lap >= 1 && lap >= priorLap && out[1] > 0) {
                    auto *map = System::CourseMap::Instance();
                    auto *cp = map->getCheckPoint(id);
                    // Match game_split.entry_offset_ms float32 operation order. Kinoko's
                    // approximate vector normalisation can differ on angled checkpoints.
                    const float dx = cp->m_right.y - cp->m_left.y;
                    const float dz = cp->m_left.x - cp->m_right.x;
                    const float len = __builtin_sqrtf(dx*dx + dz*dz);
                    if (len > 0.f) {
                        const float nx = dx/len, nz = dz/len;
                        const float mx = .5f*(cp->m_left.x + cp->m_right.x);
                        const float mz = .5f*(cp->m_left.y + cp->m_right.y);
                        constexpr float period = 1000.f/59.94f;
                        const float vx = (pos.x-prev.x)*(1.f/period);
                        const float vz = (pos.z-prev.z)*(1.f/period);
                        const float speed = vx*nx + vz*nz;
                        const float dist = (mx-prev.x)*nx + (mz-prev.z)*nz;
                        const float offset = speed > 0.f ? dist/speed : 0.f;
                        if (offset > 0.f && offset <= period) {
                            out[18] = lap*65536 + id + 1;
                            out[19] = out[1] + double(offset);
                        }
                    }
                }
            }
        }
    }
    if (j.rowMode == 1) {
        writeRow(rows);
    }
    if (j.probe == 1 && j.frames > 0) {
        probeWalls(rows + (j.rowMode == 0 ? static_cast<size_t>(j.frames - 1) * ROW : 0) + 18);
    }
    // A wall probe uses the last two fields. Only column 18 is read for
    // scoring. The finish time takes priority over the second wall value.
    if (exactMs && j.frames > 0)
        rows[(j.rowMode == 0 ? static_cast<size_t>(j.frames - 1) * ROW : 0) + 19] = exactMs;
    g_frames += static_cast<u64>(j.frames);
    if (j.dest >= 0 && !saveState(j.dest)) {
        g_slotOverflow = true;
    }
}

static u64 hashHeap() {
    u64 h = 1469598103934665603ull;
    const u64 *p = reinterpret_cast<const u64 *>(HEAP_BASE);
    for (size_t i = 0; i < g_used / 8; ++i) {
        h = (h ^ p[i]) * 1099511628211ull;
    }
    return h;
}

int main(int argc, char **argv) {
    if (argc < 5) {
        fprintf(stderr, "usage: ksw <course> <character> <vehicle> <shared memory prefix>\n");
        return 2;
    }
    _MM_SET_DENORMALS_ZERO_MODE(_MM_DENORMALS_ZERO_ON);

    void *mem = VirtualAlloc(HEAP_BASE, MEMORY_SPACE_SIZE, MEM_RESERVE | MEM_COMMIT | MEM_WRITE_WATCH, PAGE_READWRITE);
    if (mem != HEAP_BASE) {
        fprintf(stderr, "ksw: cannot place the game heap at its fixed address (error %lu)\n", GetLastError());
        return 3;
    }
    auto *heap = EGG::ExpHeap::Create(mem, MEMORY_SPACE_SIZE, DEFAULT_OPT);
    heap->setName("EGGRoot");
    heap->becomeCurrentHeap();
    EGG::SceneManager::SetRootHeap(heap);

    g_sys = KHostSystem::CreateInstance();
    KHostSystem::Config cfg;
    cfg.course = static_cast<Course>(atoi(argv[1]));
    cfg.character = static_cast<Character>(atoi(argv[2]));
    cfg.vehicle = static_cast<Vehicle>(atoi(argv[3]));
    if (!g_sys->configure(cfg)) {
        fprintf(stderr, "ksw: invalid course/character/vehicle\n");
        return 2;
    }
    g_sys->init();

    g_used = (Host::Context::RootHeapSize() + PAGE - 1) & ~(PAGE - 1);
    g_tmplHeap = static_cast<u8 *>(malloc(g_used));
    memcpy(g_tmplHeap, HEAP_BASE, g_used);
    saveSnap(g_tmplSnap);
    g_tmplSnap.pageCount = 0;
    ResetWriteWatch(HEAP_BASE, g_used);

    char name[256];
    snprintf(name, sizeof(name), "%s_ctl", argv[4]);
    g_ctl = static_cast<Control *>(mapShared(name));
    g_jobs = reinterpret_cast<Job *>(g_ctl + 1);
    snprintf(name, sizeof(name), "%s_in", argv[4]);
    g_inputs = static_cast<s32 *>(mapShared(name));
    snprintf(name, sizeof(name), "%s_rows", argv[4]);
    g_rows = static_cast<double *>(mapShared(name));

    auto *finish = System::CourseMap::Instance()->getCheckPoint(0);
    const auto &stats = Kart::KartObjectManager::Instance()->object(0)->param()->stats();
    printf("ready used %llu hash %016llx snap %llu row %d exact 1 checkpoints 1 driftType %d baseSpeed %.9g mtDuration %u lx %.9g lz %.9g rx %.9g rz %.9g\n", static_cast<unsigned long long>(g_used),
            static_cast<unsigned long long>(hashHeap()), static_cast<unsigned long long>(sizeof(Snap)), ROW,
            static_cast<int>(stats.driftType), stats.speed, stats.miniTurboDuration,
            finish->m_left.x, finish->m_left.y, finish->m_right.x, finish->m_right.y);
    fflush(stdout);

    char line[512];
    while (fgets(line, sizeof(line), stdin)) {
        if (!strncmp(line, "go", 2)) {
            // take jobs from the shared queue until it is empty
            g_frames = g_loads = g_pagesCopied = 0;
            const s64 njobs = g_ctl->njobs;
            const s64 batch = g_ctl->batch;
            for (;;) {
                s64 first = InterlockedExchangeAdd64(&g_ctl->next, batch);
                if (first >= njobs) {
                    break;
                }
                s64 last = first + batch < njobs ? first + batch : njobs;
                for (s64 i = first; i < last; ++i) {
                    runJob(g_jobs[i]);
                }
            }
            noteWrites(); // so that the page set is complete before the driver reads the count
            printf("ok %llu %llu %llu %d\n", static_cast<unsigned long long>(g_frames),
                    static_cast<unsigned long long>(g_loads), static_cast<unsigned long long>(g_pagesCopied),
                    g_slotOverflow ? 1 : 0);
        } else if (!strncmp(line, "checkpoints", 11)) {
            auto *map = System::CourseMap::Instance();
            printf("checkpoints");
            for (size_t i = 0; i < map->checkPointAccessor()->size(); ++i) {
                const auto *cp = map->getCheckPoint(i);
                printf(" %.9g %.9g %.9g %.9g", cp->m_left.x, cp->m_left.y, cp->m_right.x, cp->m_right.y);
            }
            printf("\n");
        } else if (!strncmp(line, "slots", 5)) {
            // the driver created the snapshot mapping: <pages per slot>
            unsigned long long pages = 0;
            sscanf(line + 5, "%llu", &pages);
            g_slotPages = static_cast<size_t>(pages);
            g_stride = SNAP_BYTES + g_slotPages * PAGE;
            snprintf(name, sizeof(name), "%s_st", argv[4]);
            g_states = static_cast<u8 *>(mapShared(name));
            printf("ok\n");
        } else if (!strncmp(line, "policy", 6)) {
            // the driver put a policy in shared memory
            snprintf(name, sizeof(name), "%s_pol", argv[4]);
            g_pol = static_cast<const PolicyHeader *>(mapShared(name));
            if (g_pol->nIn != FEATURES || g_pol->hidden > 1024 || g_pol->nOut > 256 || g_pol->kx > 64 || g_pol->ky > 64 ||
                    g_pol->kt > 64 || g_pol->kb > 16) {
                fprintf(stderr, "ksw: this policy does not fit the worker (inputs %d, expected %d)\n", g_pol->nIn, FEATURES);
                return 5;
            }
            const f32 *p = reinterpret_cast<const f32 *>(g_pol + 1);
            const int h = g_pol->hidden;
            g_mean = p;
            g_std = g_mean + FEATURES;
            g_stickX = g_std + FEATURES;
            g_stickY = g_stickX + g_pol->kx;
            g_trickVals = g_stickY + g_pol->ky;
            g_w0 = g_trickVals + g_pol->kt;
            g_b0 = g_w0 + FEATURES * h;
            g_w1 = g_b0 + h;
            g_b1 = g_w1 + h * h;
            g_w2 = g_b1 + h;
            g_b2 = g_w2 + h * g_pol->nOut;
            printf("ok\n");
        } else if (!strncmp(line, "feat", 4)) {
            // debug: the feature vector after running `frames` inputs from frame 0
            int inOfs = 0, frames = 0;
            sscanf(line + 4, "%d %d", &inOfs, &frames);
            loadState(-1);
            for (int f = 0; f < frames; ++f) {
                stepFrame(g_inputs + static_cast<size_t>(inOfs + f) * 4);
            }
            f32 x[FEATURES];
            features(x);
            printf("feat");
            for (int i = 0; i < FEATURES; ++i) {
                printf(" %.9g", static_cast<double>(x[i]));
            }
            printf("\n");
        } else if (!strncmp(line, "quit", 4)) {
            break;
        }
        fflush(stdout);
    }
    return 0;
}
