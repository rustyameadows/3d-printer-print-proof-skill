#include <embree4/rtcore.h>
// Optional CPU film renderer. All geometry and camera distances use mm.
// Input: per-slot linear RGB + finish, then one camera record per frame.
// The worker reads only the paired, local mesh and path files in its job folder.
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#include <omp.h>
using namespace std;
using u32 = unsigned int;
constexpr float pi = M_PI;
struct v {
    float x, y, z;
    v(float a = 0) : x(a), y(a), z(a) {}
    v(float a, float b, float c) : x(a), y(b), z(c) {}
    v operator+(v a) const { return {x + a.x, y + a.y, z + a.z}; }
    v operator-(v a) const { return {x - a.x, y - a.y, z - a.z}; }
    v operator*(v a) const { return {x * a.x, y * a.y, z * a.z}; }
    v operator*(float a) const { return {x * a, y * a, z * a}; }
    v operator/(float a) const { return *this * (1 / a); }
    v &operator+=(v a) {
        *this = *this + a;
        return *this;
    }
};
inline float dot(v a, v b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline v cross(v a, v b) { return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x}; }
inline float mag(v a) { return sqrtf(dot(a, a)); }
inline v unit(v a) { return a / sqrtf(max(dot(a, a), 1e-18f)); }
inline float sat(float a) { return min(1.f, max(0.f, a)); }
inline float sq(float a) { return a * a; }
inline float cubic(float f) { return f * f * (3 - 2 * f); }
inline float ease(float a, float b, float x) { return cubic(sat((x - a) / (b - a))); }
inline float frac(float f) { return f - floorf(f); }
inline float mix(float a, float b, float f) { return a + (b - a) * f; }
inline v mix(v a, v b, float f) { return a + (b - a) * f; }
inline u32 hash32(u32 k) {
    k ^= k >> 16;
    k *= 0x7feb352d;
    k ^= k >> 15;
    k *= 0x846ca68b;
    k ^= k >> 16;
    return k;
}
inline float rand1(u32 k) { return (hash32(k) >> 8) * 5.960464478e-8f; }
inline float noise(float a, float b) {
    int i = floorf(a), j = floorf(b);
    u32 k = i + 65537u * j;
    float u = cubic(a - i), w = cubic(b - j);
    return mix(mix(rand1(k), rand1(k + 1), u), mix(rand1(k + 65537), rand1(k + 65538), u), w) - .5;
}
struct vertex {
    v p, n, uv, t;
};
struct tri {
    u32 a, b, c;
};
constexpr int ring = 22; // Full-resolution cross section in beads.section().
struct group {
    int start, num, slot;
    vector<vertex> verts;
    vector<tri> faces;
    vector<int> cut;
    vector<int> offsets, loop; // First face of each move, and start of a welded loop.
    u32 startRing(int i) const { return faces[offsets[i]].a; }
    u32 endRing(int i) const { return faces[offsets[i] + ring - 1].c; }
    vector<int> map;
    vector<tri> small;
    RTCGeometry geo = nullptr;
    int active = 0;
};
struct path {
    float z, mat, x, y, u, wid, d, h;
};
static_assert(sizeof(path) == 32 && sizeof(vertex) == 48 && sizeof(tri) == 12 && sizeof(int) == 4);
struct finish {
    v rgb;
    int type;
};
vector<finish> palette;
float bead, modelSize, bed, firstZ;
constexpr int BRASS = -4, BAND = -5, SHAFT = -6, BED = -7;
void require(bool ok, const char *msg) {
    if (!ok)
        throw runtime_error(msg);
}
vector<group> groups;
vector<path> paths;
RTCScene scene;
RTCDevice device;
int stage;
vertex interp(vertex a, vertex b, float u) {
    return {mix(a.p, b.p, u), mix(a.n, b.n, u), mix(a.uv, b.uv, u), mix(a.t, b.t, u)};
}
// Subdivide long triangles parametrically for tighter ray traversal bounds.
// No change to surface shape, normals, layer order or the live end.
void splitLong(group &g) {
    g.map.resize(g.faces.size() + 1);
    g.small.reserve(g.faces.size());
    for (int i = 0; i < (int)g.faces.size(); i++) {
        g.map[i] = g.small.size();
        auto t = g.faces[i];
        vertex a = g.verts[t.a], b = g.verts[t.b], c = g.verts[t.c];
        float l = mag(a.p - c.p);
        if (l < 5.0) {
            g.small.push_back(t);
            continue;
        }
        if (mag(a.p - b.p) > 1.f) {
            swap(a, c);
            swap(t.a, t.c);
        }
        int n = ceil(l / 3.5);
        u32 j = t.a, k = t.b;
        for (int step = 1; step < n; step++) {
            float f = float(step) / n;
            u32 w = g.verts.size();
            g.verts.push_back(interp(a, c, f));
            g.verts.push_back(interp(b, c, f));
            g.small.push_back({j, k, w});
            g.small.push_back({k, w + 1, w});
            j = w;
            k = w + 1;
        }
        g.small.push_back({j, k, t.c});
    }
    g.map.back() = g.small.size();
}
// The first 22 triangles of each move span the opening and closing
// rings. Caps may appear between them and the other 22 triangles.
// Preserve this order to interpolate the active ring along the move.
void readmesh() {
    ifstream f("r.dat", ios::binary | ios::ate);
    streamoff bytes = f.tellg();
    require(bytes > 0 && bytes % 32 == 0 && bytes <= 600000 * 32, "Invalid path file");
    paths.resize(bytes / 32);
    f.seekg(0);
    require(bool(f.read((char *)paths.data(), bytes)), "Cannot load paths");
    firstZ = paths[0].z;
    bed = firstZ - paths[0].h;
    modelSize = bead;
    for (auto &p : paths) {
        require(p.d > 0 && p.h > 0 && p.mat >= 0 && p.mat < palette.size(), "Invalid extrusion");
        bed = min(bed, p.z - p.h);
        modelSize = max({modelSize, abs(p.x) * 2, abs(p.y) * 2, abs(p.u) * 2, abs(p.wid) * 2});
    }
    f.close();
    f.open("mesh.dat", ios::binary);
    int d[5], next = 0;
    while (next < int(paths.size())) {
        require(bool(f.read((char *)d, 20)), "Missing mesh block");
        group g;
        g.start = d[0];
        g.num = d[1];
        g.slot = d[2];
        require(g.start == next && g.num > 0 && g.num <= int(paths.size()) - next && g.slot >= 0 &&
                    g.slot < int(palette.size()),
                "Invalid mesh group");
        require(d[3] > 0 && d[4] > 0 && d[3] <= 224LL * g.num && d[4] <= 440LL * g.num,
                "Invalid mesh size");
        g.verts.resize(d[3]);
        g.faces.resize(d[4]);
        g.cut.resize(d[4]);
        f.read((char *)g.verts.data(), d[3] * 48LL);
        f.read((char *)g.faces.data(), d[4] * 12LL);
        f.read((char *)g.cut.data(), d[4] * 4LL);
        require(bool(f), "Incomplete mesh block");
        size_t k = 0;
        int run = 0;
        g.loop.resize(g.num, -1);
        for (int i = next; i < next + g.num; ++i) {
            size_t begin = k;
            require(paths[i].mat == g.slot, "Filament slot mismatch");
            while (k < g.cut.size() && g.cut[k] == i) {
                tri t = g.faces[k++];
                require(max({t.a, t.b, t.c}) < g.verts.size(), "Invalid triangle index");
            }
            require(k - begin >= 2 * ring, "Missing bead ring");
            g.offsets.push_back(begin);
            int j = i - next;
            if (!j || g.endRing(j - 1) != g.startRing(j))
                run = j;
            if (g.endRing(j) == g.startRing(run))
                fill(g.loop.begin() + run, g.loop.begin() + j + 1, run);
        }
        require(k == g.cut.size(), "Unsorted mesh block");
        next += g.num;
        groups.push_back(move(g));
    }
    stage = groups.size();
#pragma omp parallel for schedule(dynamic)
    for (int j = 0; j < stage; j++)
        splitLong(groups[j]);
    groups.resize(stage + 4);
}
void setgeo(int id, int size) {
    group &g = groups[id];
    if (g.active == size && id < stage)
        return;
    if (g.geo) {
        rtcDetachGeometry(scene, id);
        rtcReleaseGeometry(g.geo);
        g.geo = nullptr;
    }
    g.active = size;
    if (!size)
        return;
    g.geo = rtcNewGeometry(device, RTC_GEOMETRY_TYPE_TRIANGLE);
    require(g.geo != nullptr, "Cannot allocate Embree geometry");
    rtcSetGeometryBuildQuality(g.geo, RTC_BUILD_QUALITY_MEDIUM);
    rtcSetSharedGeometryBuffer(g.geo, RTC_BUFFER_TYPE_VERTEX, 0, RTC_FORMAT_FLOAT3, g.verts.data(), 0,
                               sizeof(vertex), g.verts.size());
    rtcSetSharedGeometryBuffer(g.geo, RTC_BUFFER_TYPE_INDEX, 0, RTC_FORMAT_UINT3,
                               id < stage ? g.small.data() : g.faces.data(), 0, sizeof(tri),
                               id < stage ? g.map[size] : size);
    rtcCommitGeometry(g.geo);
    rtcAttachGeometryByID(scene, g.geo, id);
    require(rtcGetDeviceError(device) == RTC_ERROR_NONE, "Embree attachment failed");
}
void lathe(group &g, v cen, vector<pair<float, float>> pts, int mat, v axis = v(0, 0, 1), float zs = 1,
           int sides = 192) {
    g.slot = -mat;
    v i = unit(cross(axis, abs(axis.z) > .5 ? v(0, 1, 0) : v(0, 0, 1))), j = cross(axis, i);
    for (int k = 1; k < (int)pts.size(); k++) {
        auto [a, h] = pts[k - 1];
        auto [b, w] = pts[k];
        int s = g.verts.size();
        for (int l = 0; l < sides; l++) {
            float t = 2 * pi * l / sides;
            v radial = i * cosf(t) + j * sinf(t);
            v n = unit(radial * (w - h) - axis * (b - a));
            n = unit(v(n.x, n.y, n.z / zs));
            for (int u = 0; u < 2; u++) {
                float r = u ? b : a, z = u ? w : h;
                v off = (radial * r + axis * z) * v(1, 1, zs) * clamp(bead / .42f, .45f, 2.f);
                g.verts.push_back({cen + off, n, v(z, r, 0), cross(axis, radial)});
            }
            u32 m = s + l * 2, y = s + ((l + 1) % sides) * 2;
            g.faces.push_back({m, y, m + 1});
            g.faces.push_back({m + 1, y, y + 1});
        }
    }
}
void cap(group &live, u32 base, u32 stride, v center, v axis, const path &p) {
    u32 before = base, step = stride;
    float radius = p.d * .5f;
    for (int z = 1; z <= 5; z++) {
        float angle = z * pi / 10.12f;
        float si = sinf(angle), co = cosf(angle);
        u32 next = live.verts.size();
        for (int i = 0; i < ring; i++) {
            vertex e = live.verts[base + stride * i];
            e.p = center + (e.p - center) * co + axis * (radius * si);
            e.n = unit(e.n * co + axis * (si * p.h / p.d));
            live.verts.push_back(e);
            u32 j = before + step * i, l = before + step * ((i + 1) % ring);
            live.faces.push_back({j, l, next + (i + 1) % ring});
            live.faces.push_back({j, next + (i + 1) % ring, next + i});
        }
        before = next;
        step = 1;
    }
    u32 top = live.verts.size();
    live.verts.push_back({center + axis * radius, axis, v(0), axis});
    for (int i = 0; i < ring; i++)
        live.faces.push_back({before + i, before + (i + 1) % ring, top});
}
v head;
int nozzle;
void prep(int idx, float f, int noz, float lift, float span) {
    // On a complete move use its original caps and joins. Interpolate only
    // the growing bead, keeping the tip on the path endpoint even at f=1.
    path p = paths[idx];
    v a(p.x, p.y, p.z - p.h * .5), b(p.u, p.wid, p.z - p.h * .5);
    v d = unit(b - a);
    v q = mix(a, b, f);
    head = q + v(0, 0, p.h * .5 + .002 + (noz ? lift : 0));
    int complete = idx + (f >= 1);
    for (int i = 0; i < stage; i++) {
        auto &g = groups[i];
        int m = complete >= g.start + g.num ? (int)g.faces.size()
                : complete <= g.start       ? 0
                                            : g.offsets[complete - g.start];
        setgeo(i, m);
    }
    for (int k = stage; k < stage + 4; k++) {
        setgeo(k, 0);
        groups[k].verts.clear();
        groups[k].faces.clear();
    }
    nozzle = noz;
    // Use shared vertex IDs to distinguish a welded joint from a new stroke
    // at the same XY. Only exposed ends need a temporary cap.
    for (int k = 0; k < stage; k++) {
        auto &g = groups[k];
        int j = idx - g.start;
        if (j < 0 || j >= g.num)
            continue;
        bool fromPrev = j && g.endRing(j - 1) == g.startRing(j);
        bool toNext = j + 1 < g.num && g.endRing(j) == g.startRing(j + 1);
        if (f >= 1 && !toNext)
            break;
        auto &live = groups[stage];
        live.slot = p.mat;
        int o = g.offsets[j];
        for (int i = 0; i < ring; i++) {
            vertex start = g.verts[g.faces[o + i].a];
            vertex end = g.verts[g.faces[o + (i + ring - 1) % ring].c];
            live.verts.push_back(start);
            live.verts.push_back(interp(start, end, f));
            if (f < 1) {
                u32 x = 2 * i, y = (2 * i + 2) % (2 * ring);
                live.faces.push_back({x, y, y + 1});
                live.faces.push_back({x, y + 1, x + 1});
            }
        }
        cap(live, 1, 2, q, d, p);
        if (g.loop[j] >= 0 && fromPrev) {
            int first = g.loop[j];
            path entry = paths[g.start + first];
            v start(entry.x, entry.y, entry.z - .5f * entry.h);
            v axis = unit(v(entry.x - entry.u, entry.y - entry.wid, 0));
            u32 base = live.verts.size();
            for (int i = 0; i < ring; i++)
                live.verts.push_back(g.verts[g.faces[g.offsets[first] + i].a]);
            cap(live, base, 1, start, axis, entry);
        } else if (!fromPrev && (f < 1 || g.loop[j] >= 0)) {
            cap(live, 0, 2, a, d * -1, p);
        }
        break;
    }
    if (nozzle) {
        lathe(groups[stage + 1], head,
              {{.192, .21},   {.196, .03},   {.222, .0005}, {.39, .0005},  {.445, .042},
               {.472, .124},  {1.799, 2.24}, {1.84, 2.29},  {2.11, 2.335}, {2.145, 2.385},
               {2.153, 2.89}, {2.108, 2.95}, {2.03, 2.962}, {2.03, 3.04},  {2.13, 3.076},
               {2.15, 3.12},  {2.15, 3.33},  {2.09, 3.39},  {1.92, 3.42},  {1.92, 3.91}},
              4);
        lathe(groups[stage + 2], head,
              {{1.92, 3.60}, {2.51, 3.60}, {2.56, 3.65}, {2.56, 3.89}, {2.51, 3.94}, {2.51, 4.29}}, 5);
        lathe(groups[stage + 3], head,
              {{2.45, 3.91},
               {3.08, 3.93},
               {3.18, 3.99},
               {3.28, 4.14},
               {3.28, 4.46},
               {3.25, 4.5},
               {3.25, 4.67},
               {3.29, 4.73},
               {3.29, 7.36},
               {3.10, 7.49},
               {3.10, 8.17},
               {5.73, 8.17},
               {5.8, 8.27},
               {5.8, max(22.f, span * 2.6f)}},
              6);
    }
    for (int k = stage; k < stage + 4; k++)
        if (groups[k].faces.size())
            setgeo(k, groups[k].faces.size());
    rtcCommitScene(scene);
    require(rtcGetDeviceError(device) == RTC_ERROR_NONE, "Embree scene build failed");
}
struct view {
    int frame, W, H, idx, noz;
    float f, az, el, span, roll, dof, light, bright, fd;
    v at;
    int cut;
    float sweep, lift, lens;
};
struct pix {
    float z;
    v n;
    float uV, q, shadow, ao;
    int mat;
    float rough;
};
vector<pix> pixels;
vector<v> result;
const v up = {0, 0, 1};
inline float visible(v p, v d, float l) {
    RTCRay ray = {p.x, p.y, p.z, .002f, d.x, d.y, d.z, 0, l, 0xffffffff, 0, 0};
    rtcOccluded1(scene, &ray);
    return ray.tfar < 0 ? 0 : 1;
}
int W, H;
v eye, lookdir, rightvec, upvec, key, viewaxis, SX, SY;
float distance0, focal, farPlane;
inline v direction(float x, float y) { return viewaxis + SX * x + SY * y; }
void camera(view c) {
    W = c.W;
    H = c.H;
    pixels.resize(W * H);
    result.resize(W * H);
    float a = c.az * pi / 180, e = c.el * pi / 180, r = c.roll * pi / 180;
    v right(cosf(a), sinf(a), 0);
    lookdir = v(-sinf(a) * cosf(e), cosf(a) * cosf(e), -sinf(e));
    v high = cross(right, lookdir);
    rightvec = right * cosf(r) + high * sinf(r);
    upvec = high * cosf(r) - right * sinf(r);
    // Horizontal field width at the target, for a 36 mm sensor.
    distance0 = c.span * c.lens / 36.f;
    focal = c.lens * W / 36.f;
    farPlane = distance0 + 20.f * max(modelSize, c.span);
    eye = c.at - lookdir * distance0;
    SX = rightvec / focal;
    SY = upvec * (-1 / focal);
    viewaxis = lookdir - SX * (W * .5f - .5f) - SY * (H * .5f - .5f);
    key = unit(v(cosf(c.light), sinf(c.light), .735));
}
inline void trace(int x0, int y, int z0, view c) {
    RTCRayHit8 packet{};
    alignas(32) int mask[8] = {-1, -1, -1, -1, -1, -1, -1, -1};
    for (int i = 0; i < 8; i++) {
        v D = direction(x0 + i, y);
        packet.ray.org_x[i] = eye.x;
        packet.ray.org_y[i] = eye.y;
        packet.ray.org_z[i] = eye.z;
        packet.ray.dir_x[i] = D.x;
        packet.ray.dir_y[i] = D.y;
        packet.ray.dir_z[i] = D.z;
        packet.ray.tnear[i] = .001f;
        // When a wide-angle lens crosses the horizon, still test the model
        // and tool up to a finite far plane. Never project upward rays onto the bed.
        packet.ray.tfar[i] =
            D.z < -1e-6f ? clamp((eye.z - bed + .003f) / (-D.z), .002f, farPlane) : farPlane;
        packet.ray.time[i] = 0;
        packet.ray.mask[i] = 0xffffffff;
        packet.ray.id[i] = 0;
        packet.ray.flags[i] = 0;
        packet.hit.geomID[i] = RTC_INVALID_GEOMETRY_ID;
    }
    RTCIntersectArguments args;
    rtcInitIntersectArguments(&args);
    args.flags = RTC_RAY_QUERY_FLAG_COHERENT;
    rtcIntersect8(mask, scene, &packet, &args);
    for (int i = 0; i < 8; i++) {
        int x = x0 + i, z = z0 + i;
        pix &s = pixels[z];
        v dir = direction(x, y);
        RTCRayHit h;
        h.hit.geomID = packet.hit.geomID[i];
        h.hit.primID = packet.hit.primID[i];
        h.hit.u = packet.hit.u[i];
        h.hit.v = packet.hit.v[i];
        s.z = packet.ray.tfar[i];
        v p = eye + dir * s.z;
        if (h.hit.geomID != RTC_INVALID_GEOMETRY_ID) {
            const group &g = groups[h.hit.geomID];
            tri t = (h.hit.geomID < unsigned(stage) ? g.small : g.faces)[h.hit.primID];
            const vertex &a = g.verts[t.a], &b = g.verts[t.b], &d = g.verts[t.c];
            float u = h.hit.u, w = h.hit.v, k = 1 - u - w;
            v n = unit(a.n * k + b.n * u + d.n * w);
            if (dot(dir, n) > .1)
                n = n * -1;
            s.mat = g.slot;
            v uv = a.uv * k + b.uv * u + d.uv * w;
            if (s.mat >= 0) {
                v tan = unit(a.t * k + b.t * u + d.t * w);
                v crossdir = cross(n, tan);
                float grain = noise(uv.x * .92 + uv.z, uv.y * 23 + uv.z) +
                              .55f * noise(uv.x * 4 + uv.z, uv.y * 54 - uv.z);
                float broad = noise(uv.x * 2.6 + uv.z, uv.y * 7.4 + uv.z);
                float grit = noise((p.x + p.z) * 30, p.y * 30);
                float mask = 1 - .70f * ease(22, 94, c.span);
                n = unit(n + crossdir * ((.109 * grain + .067 * broad) * mask) +
                         tan * ((.014f * broad + .044f * grit) * mask));
                s.uV = grain;
                s.q = grit;
                s.rough = broad;
            } else {
                float lathemark = noise(uv.x * 84, uv.y * 21.4f);
                float speck = noise(p.x * 42, p.y * 42);
                s.uV = lathemark;
                s.q = speck;
                s.rough = 0;
                n = unit(n + up * (.029f * lathemark + .014f * speck));
            }

            s.n = n;
        } else {
            s.mat = BED;
            s.n = up;
            s.q = s.z >= farPlane ? 0.f : noise(p.x * 11, p.y * 11) * .45 + noise(p.x * 24, p.y * 24) * .65;
            s.rough = s.uV = 0;
        }
    }
}
inline void shadows(int x, int y, int j) {
    pix &s = pixels[j];
    v ray = direction(x, y);
    v p = eye + ray * s.z + s.n * .005;
    float ax = frac(.754877666f * x + .569840291f * y);
    float ay = frac(.569840291f * x - .754877666f * y);
    v d = key + v(-key.y, key.x, 0) * ((ax - .5) * .94f) + up * ((ay - .5) * .59f);
    s.shadow = dot(d, s.n) < -.16 ? 1 : visible(p, d, 26);
    float phi = 6.2831853f * frac(.24512233f * x + .43015971f * y);
    float q = frac(.342431f * x + .32513f * y);
    float r = sqrtf(1 - q * q);
    v a = unit(s.n + v(r * cosf(phi), r * sinf(phi), 2 * q - 1));
    s.ao = (a.z < 0 && p.z - bed < -a.z * 1.35f) ? .16 : visible(p, a, 1.15f);
}
inline float smoothPow(float x, float power) { return exp2f((x - 1) * power); }
inline float strip(v r, v at, float sx, float sy) {
    v side = unit(cross(at, up)), ort = cross(at, side);
    float u = dot(r, side) * sx, b = dot(r, ort) * sy;
    return ease(.12, .55, dot(r, at)) * exp2f(-u * u - b * b);
}
inline float band(float r, float c, float w) {
    float d = (r - c) / w;
    return exp2f(-d * d);
}
inline v steel(v p, v R, int mat, float uv, float q, float oc) {
    float yaw = atan2f(R.y, R.x), Z = R.z;
    float shape = mat == 6 ? .36f : 1;
    float sharp = mat == 6 ? 1.28f : 1;
    float reflect = 0.f;
    reflect += .62 * band(yaw, -2.31, .47 * sharp);
    reflect += 1.75 * band(yaw, -1.86, .151 * sharp);
    reflect += 1.35 * band(yaw, -.07, .21 * sharp);
    reflect += 3.1 * band(yaw, .119, .08 * sharp);
    reflect += .20 * band(yaw, -.354, .62 * sharp);
    reflect += .12 * band(yaw, -.982, .24);
    reflect += 3.3 * band(yaw, 1.414, .34f);
    reflect += .8 * band(yaw, 2.792, .12f);
    reflect += 1.44 * band(yaw, -3.0, .145f);
    float above = ease(-1, -.4, Z);
    v chrome = v(.009, .013, .016) + mix(v(.55, .69, .91), v(1, .875, .65), ease(-1.86, .4, yaw)) *
                                         (reflect * shape * (.115 + .52 * above));
    chrome += v(.19, .25, .35) * (.5 * sq(1.f - abs(Z)) + .26) * band(yaw, -.96, .38);
    chrome += v(1.33, 1.41, 1.60) * band(Z, -.96, .052) * .3;
    if (mat == 4)
        chrome = chrome * v(1.22, .727, .356) + v(.014, .009, .003);
    if (mat == 4) {
        float fine = band(R.z, -.68, .052);
        chrome += v(1, .83, .55) * .46f * fine + v(.137, .197, .315) * band(yaw, 1.98, .124);
        chrome += v(.069, .079, .11) * ease(-.38, -.88, Z) * ease(0, 3 * bead, head.z - firstZ);
    }
    if (mat == 5)
        chrome = chrome * v(1, .5, .14) + v(.14, .03, .01);
    if (mat == 6)
        chrome = chrome * .088 + v(.012, .013, .02);
    float line = sinf((p.z - head.z) * 390.f) + sinf((p.z - head.z) * 185.f);
    return chrome * ((.98 + .028 * line + .14 * uv + .07 * q) * (.32 + .68 * oc));
}
inline void shade(int x, int y, int j, view c) {
    pix s = pixels[j];
    v ray = direction(x, y), V = unit(ray * -1), p = eye + ray * s.z, n = s.n;
    int m = s.mat;
    float shadow = 0, oc = 0, weight = 0;
    float tol = .103 + 3.5 * s.z / focal;
    if (m == BED)
        tol = 1.3;
    int rad = m == BED ? 10 : 6;
    int gx = (x / 2) * 2, gy = (y / 2) * 2;
    for (int k = -rad; k <= rad; k += 2) {
        int vj = min(H - 2, max(0, gy + k + (rad & 1))) * W;
        for (int l = -rad; l <= rad; l += 2) {
            const pix &t = pixels[vj + min(W - 2, max(0, gx + l + (rad & 1)))];
            float dist = (sq(float(k)) + sq(float(l))) / (rad * rad);
            float w = 1 / (1 + sq((s.z - t.z) / tol) + dist * 1.8f);
            if (s.mat != t.mat)
                w *= .07;
            weight += w;
            shadow += w * t.shadow;
            oc += w * t.ao;
        }
    }
    shadow = shadow / weight;
    oc = oc / weight;
    v R = n * (2 * dot(n, V)) - V;
    v color;
    if (m < 0 && m != BED)
        color = steel(p, R, -m, s.uV, s.q, oc);
    else if (m == BED) {

        // Keep the set continuous from a macro of the tool to the full build.
        // Local reflections fade with scale, independently of nozzle visibility.
        float scale = 100.f / modelSize;
        float spot = band((p.x - .67f * p.y) * scale, 53 + 23 * (c.light - 1.4f), 47);
        float glow = band((p.x * .54f + p.y) * scale, -53, 55);
        v base = v(.004, .008, .017) + v(.030, .061, .10) * spot + v(.015, .022, .044) * glow;
        base = base * (.68 + .32 * ease(-61, 31, p.y * scale));
        float axial = ((x - W * .5f) + y * .62f) / W;
        v near = v(.009, .013, .021) + v(.076, .124, .172) * band(axial, .36f - .19f * c.light, .48f) +
                 v(.145, .080, .032) * band(axial, .84f, .29f);
        base = mix(near * (.51f + .59f * sat(float(y) / H)), base, ease(27 * bead, 142 * bead, c.span));
        float contact = 1;
        if (nozzle)
            contact -= .82f * exp2f(-.55f * (sq(p.x - head.x) + sq(p.y - head.y) + sq(head.z - bed)));
        base = mix(base, v(.014, .023, .040), ease(.55f * farPlane, farPlane, s.z));
        float grain = s.q * (1.14f - 1.02f * ease(14, 100, c.span));
        color = base * ((1 + grain) * contact * (.24f + .76f * oc) * (.29f + .71f * shadow));
    } else {
        float facing = sat(dot(n, V));
        float fresnel = powf(1 - facing, 4);
        float light = sat(dot(key, n) * .84 + .16);
        float sides = sat(dot(unit(v(-.81, -.28, .6)), n) * .85 + .15);
        float back = sat(dot(unit(v(-.45, .89, .55)), n) * .89 + .11);
        float grain = s.uV;
        float tooth = .98 + grain * .045 + s.q * .042;
        v base = palette[m].rgb;
        float bounce = (.3f + .7f * oc);
        v irradiance = v(.065, .080, .098) + v(.107, .163, .28) * sides + v(.132, .167, .24) * back +
                       v(1.24, 1.088, .91) * (light * (.09 + .91 * shadow));
        bool silky = palette[m].type == 2, matte = palette[m].type == 1;
        float spread = 1 + .48 * s.rough + .15 * grain - .22 * silky + .50 * matte;
        v sky = unit(v(-.55, .81, .68));
        float refl = strip(R, key, 2.3f / spread, 3.5f / spread) * (.16 + .84 * shadow);
        float soft = strip(R, sky, 1.27f / spread, 5.f / spread);
        float shine = strip(R, unit(v(-.86, -.3, .38)), 3.4f / spread, 2.9f / spread);
        float sheen = strip(R, unit(v(.27, .15, 1)), 1.61f / spread, 4.26f / spread);
        v spec = v(1, .86, .63) * refl + v(.61, .77, 1.08) * soft * .64 + v(.47, .64, .89) * shine * .26 +
                 v(.82, .85, 1) * sheen * .11;
        v F = silky ? mix(v(.12), base, .23) : v(.092, .094, .098);
        v shinecol = (F + v(.53) * fresnel) * spec * (1.6f / (spread * spread));
        shinecol += v(.054, .076, .099) * fresnel;

        float off = (p.x - c.at.x) * cosf(c.light + .48f) + (p.y - c.at.y) * sinf(c.light + .48f);
        float window = band(off, .08 * c.span, c.span * .44);
        irradiance = irradiance * (.54f + .46f * window);
        float sweep = c.sweep;
        float xx = dot(p - c.at, rightvec) / c.span + dot(p - c.at, upvec) * .28 / c.span;
        float wash = sweep >= 0 ? band(xx, -.91 + 1.85 * sweep, .24) : .0;
        float pin = sweep >= 0 ? band(xx, -.91 + 1.85 * sweep, .065) : .0;
        shinecol += v(.26, .24, .21) * (.22f * wash + pin) * sat(.41 + .59 * dot(R, key)) *
                    (.16 + .84 * shadow) * (.25 + .75 * sat(dot(n, V)));
        irradiance = irradiance * (sweep >= 0 ? .88f + .31f * wash : 1.f);
        color = (base * irradiance * tooth + shinecol) * bounce;
        if (sweep >= 0 && c.span < modelSize * .4f)
            color += v(.064, .030, .008) * sat(.82 - 2 * xx) * (1 - sweep);

        if (nozzle) {
            float d = sq(p.x - head.x) + sq(p.y - head.y) + sq(c.lift);
            color = color * (1 - .18f * exp2f(-.86f * d));
        }
        if (p.z <= firstZ + .001f) {
            v original = color;
            color += base * (.148f + .10f * dot(n, V)) * (.52f + .48f * oc);
            color += v(.68, .84, 1.01) * strip(R, unit(v(-.9, .53, .38)), 2.1f, 4.5f) * .36f;
            color = color * (.62f + .38f * ease(.0, bead * .2, p.z - bed));
            color = mix(color, original, ease(24 * bead, 90 * bead, c.span));
        }
    }
    if (nozzle)
        color = color * mix(.90 + .19f * ease(-.45, .32, dot(p - head, key) / c.span), 1.f,
                            ease(0, 8 * bead, c.lift));
    float edge = sq((x - W * .5f) / W) + sq((y - H * .5f) / H);
    result[j] = color * ((1.067 - 1.35 * edge) * c.bright);
}
float tone(float x) {
    x = max(0.f, x - .0014f);
    return sqrtf(sat((x * (1.42f * x + .233f)) / (x * (1.37f * x + .729f) + .232f)));
}
struct RGB {
    unsigned char r, g, b;
};
vector<RGB> rgb;
struct opticframe {
    v eye, dir, right, high, head;
    float focal;
    int frame = -100, cut, width, height;
} other{};
vector<v> blurred;
inline bool machine(int j) { return pixels[j].mat < 0 && pixels[j].mat != BED; }
// Use camera projections and actual nozzle velocity to expose through part of
// the shutter cycle. Do not blend across the edge of the tool or between cuts.
void motion(view c) {
    if (c.frame == other.frame + 1 && c.cut == other.cut && W == other.width && H == other.height) {
        float shutter = nozzle ? .32f : .41f;
        blurred.resize(result.size());
#pragma omp parallel for schedule(dynamic, 12)
        for (int y = 0; y < H; y++)
            for (int x = 0; x < W; x++) {
                int j = y * W + x;
                bool tool = machine(j);
                v off = eye - other.eye + direction(x, y) * pixels[j].z;
                if (tool)
                    off += other.head - head;
                float k = other.focal / max(.001f, dot(off, other.dir));
                float dx = (dot(off, other.right) * k + .5f * (W - 1) - x) * shutter;
                float dy = (-dot(off, other.high) * k + .5f * (H - 1) - y) * shutter;
                float maxdim = max(abs(dx), abs(dy));
                if (maxdim < .96f || maxdim > W * .5f) {
                    blurred[j] = result[j];
                    continue;
                }
                int n = min(14, int(.5f * maxdim + .5f));
                v col = result[j];
                float w = 1;
                for (int z = -n; z <= n; z++) {
                    if (z == 0)
                        continue;
                    float a = z / (2.f * n + 1);
                    int s =
                        clamp(int(x + dx * a + .5f), 0, W - 1) + W * clamp(int(y + dy * a + .5f), 0, H - 1);
                    if (tool != machine(s))
                        continue;
                    float b = 1.f - .82f * a * a;
                    col += result[s] * b;
                    w += b;
                }
                blurred[j] = col / w;
            }
        swap(blurred, result);
    }
    other = {eye, lookdir, rightvec, upvec, head, focal, c.frame, c.cut, W, H};
}
void photograph(view c, string out);
void render(view c, string out) {
    auto t = omp_get_wtime();
    camera(c);
    prep(c.idx, c.f, c.noz, c.lift, c.span);
    auto b = omp_get_wtime();
#pragma omp parallel for schedule(dynamic, 4)
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x += 8)
            trace(x, y, y * W + x, c);
    auto a = omp_get_wtime();
#pragma omp parallel for schedule(dynamic, 4)
    for (int y = 0; y < H; y += 2)
        for (int x = 0; x < W; x += 2)
            shadows(x, y, y * W + x);
    auto d = omp_get_wtime();
#pragma omp parallel for schedule(dynamic, 4)
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++)
            shade(x, y, y * W + x, c);
    auto e = omp_get_wtime();
    motion(c);
    photograph(c, out);
    auto f = omp_get_wtime();
    fprintf(stderr, "%d prep %.3f rays %.3f shadow %.3f shade %.3f film %.3f total %.3f\n", c.frame, b - t,
            a - b, d - a, e - d, f - e, f - t);
}
int main() try {
    int n;
    require(bool(cin >> n >> bead) && n > 0 && n <= 65536 && bead > 0, "Invalid palette header");
    palette.resize(n);
    for (auto &entry : palette) {
        v &col = entry.rgb;
        require(bool(cin >> col.x >> col.y >> col.z >> entry.type) && entry.type >= 0 && entry.type <= 2,
                "Invalid palette entry");
    }
    readmesh();
    device = rtcNewDevice(nullptr);
    require(device, "Cannot initialize Embree");
    scene = rtcNewScene(device);
    require(scene, "Cannot create Embree scene");
    rtcSetSceneFlags(scene, RTC_SCENE_FLAG_DYNAMIC);
    rtcSetSceneBuildQuality(scene, RTC_BUILD_QUALITY_LOW);
    view c;
    while (cin >> ws && cin.peek() != EOF) {
        require(bool(cin >> c.frame >> c.W >> c.H >> c.idx >> c.f >> c.noz >> c.at.x >> c.at.y >> c.at.z >>
                     c.span >> c.az >> c.el >> c.roll >> c.dof >> c.light >> c.bright >> c.fd >> c.cut >>
                     c.sweep >> c.lift >> c.lens),
                "Incomplete frame record");
        require(c.W > 0 && c.W <= 16384 && c.H > 0 && c.H <= 16384 && c.W % 8 == 0 && c.H % 2 == 0 &&
                    c.span > 0 && c.el > 0 && c.el <= 90 && c.lens > 0,
                "Invalid view");
        require(c.frame >= 0 && c.idx >= 0 && c.idx < (int)paths.size() && c.f >= 0 && c.f <= 1 &&
                    c.lift >= 0,
                "Invalid path sample");
        char filename[32];
        snprintf(filename, sizeof(filename), "%06d.rgb", c.frame);
        render(c, filename);
    }
    for (auto &g : groups)
        if (g.geo)
            rtcReleaseGeometry(g.geo);
    rtcReleaseScene(scene);
    rtcReleaseDevice(device);
    return 0;
} catch (const exception &ex) {
    cerr << "Print Proof optics: " << ex.what() << '\n';
    return 1;
}
struct fpx {
    v col;
    float blur;
};
vector<fpx> smallbuf;
vector<v> fin;
void photograph(view c, string out) {
    int w = W / 2, h = H / 2;
    fin.resize(w * h);
    smallbuf.resize(w * h);
    rgb.resize(W * H);
    auto coc = [&](int j) {
        float d = pixels[j].z;
        return min(W * .055f, abs((d - distance0 - c.fd) * distance0 / d) * (c.dof * W / c.span));
    };
#pragma omp parallel for
    for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++) {
            int j = (y * 2) * W + x * 2;
            v a = (result[j] + result[j + 1] + result[j + W] + result[j + W + 1]) * .25;
            smallbuf[y * w + x] = {a, .125f * (coc(j) + coc(j + 1) + coc(j + W) + coc(j + W + 1))};
        }
    const int N = 65;
    float ax[N], ay[N], rs[N];
    for (int i = 0; i < N; i++) {
        rs[i] = sqrtf((i + .46f) / N);
        ax[i] = rs[i] * cosf(2.399963f * i);
        ay[i] = rs[i] * sinf(2.399963f * i);
    }
#pragma omp parallel for schedule(dynamic, 8)
    for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++) {
            int j = y * w + x;
            fpx p = smallbuf[j];
            float r = p.blur;
            if (r < .48) {
                fin[j] = p.col;
                continue;
            }
            v a = p.col * .49;
            float wt = .49;
            int step = r < 2 ? 4 : r < 5 ? 2 : 1;
            for (int i = 0; i < N; i += step) {
                int xx = clamp(int(x + ax[i] * r + .5f), 0, w - 1);
                int yy = clamp(int(y + ay[i] * r + .5f), 0, h - 1);
                fpx pp = smallbuf[xx + yy * w];
                float ff = sat((pp.blur - r * rs[i] + .55f) * .97f);
                ff = ff * (.86f + .14f * rs[i]);
                a += pp.col * ff;
                wt += ff;
            }
            fin[j] = a / wt;
        }
#pragma omp parallel for
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            int j = y * W + x;
            int a = x >> 1, b = y >> 1;
            int aa = clamp(a + ((x & 1) ? 1 : -1), 0, w - 1), bb = clamp(b + ((y & 1) ? 1 : -1), 0, h - 1);
            v blurred = mix(mix(fin[b * w + a], fin[b * w + aa], .25),
                            mix(fin[bb * w + a], fin[bb * w + aa], .25), .25);
            v col = result[j];
            float r = coc(j);
            if (x > 0 && y > 0 && x < W - 1 && y < H - 1) {
                v near = (result[j - 1] + result[j + 1] + result[j - W] + result[j + W]) * .25;
                col = mix(col, near, .34 + .32 * sat(r));
            }
            col = mix(col, blurred, ease(.33f, 2.2f, r));
            float gr = (rand1(j + c.frame * 921007u) - .5) * 2.7f;
            float L = dot(col, v(.215, .715, .07));
            col = mix(v(L), col, 1.105f);
            auto tm = [&](float f) { return (unsigned char)(sat(tone(f) + gr / 255.f) * 255.f + .5f); };
            rgb[j] = {tm(col.x), tm(col.y), tm(col.z)};
        }
    ofstream f(out, ios::binary);
    f.write((char *)rgb.data(), rgb.size() * 3);
    f.close();
    require(bool(f), "Failed to save frame");
}
