# -*- coding: utf-8 -*-
"""
Is the project detailed enough for seals? Shared check of the 2D, 3D and "Build" plugins.

Everything is expressed per typical seal length L (the "Typical seal length" of the 2D plugin,
default 1.3 m): how many photo pixels, mesh edges or orthomosaic pixels fit along one seal.

  photos (3D)     effective depth-map pixel = photo GSD x depth-map downscale (Ultra 1, High 2...)
  mesh (3D)       median edge length of the mesh (random faces)
  DEM (3D)        DEM pixel
  orthomosaic (2D) orthomosaic pixel

Thresholds (samples per seal length; good >= first, usable >= second, else insufficient) were set
on a project that measured well in 3D: DJI Mini 2 at 20 m, Ultra depth maps, mesh of 50 M faces
(photos 0.66 cm/px -> 197 per 1.3 m seal, mesh edges 1.8 cm -> 71, orthomosaic 1 cm -> 130).
For a 1.3 m seal: photos good <= 0.76 cm, usable <= 1.44 cm; mesh/DEM good <= 2.4 cm, usable <= 3.7 cm;
orthomosaic good <= 1.2 cm, usable <= 1.9 cm. Larger animals (sea lions) need proportionally less.

The same report says whether the scale of the project can be trusted (scale_check). A scale measured with
"Seals/Scale" (by rods or through the rocks shared with a flight with rods) decides; without it the camera
location error and the reprojection error decide, the figures of the Metashape processing report.
"""
import math
import random

from metashape_plugin.common import Metashape, _crs_kind, _qt

SEAL_LEN_DEFAULT = 1.3
THR = {"photo3d": (170, 90), "mesh3d": (55, 35), "dem3d": (55, 35), "ortho2d": (110, 70)}
ORDER = {"good": 0, "usable": 1, "unknown": 2, "unverified": 2, "insufficient": 3, "wrong": 3, "missing": 4}
COLORS = {"good": "#1a7f37", "usable": "#b35900", "unknown": "#6e6e6e", "insufficient": "#c62828",
          "missing": "#c62828", "unverified": "#b35900", "wrong": "#c62828"}
WORDS = {"good": "good", "usable": "usable (less reliable)", "unknown": "unknown",
         "insufficient": "insufficient", "missing": "missing", "unverified": "not verified", "wrong": "wrong"}
DM_NAMES = {0: "Highest", 1: "Ultra", 2: "High", 4: "Medium", 8: "Low", 16: "Lowest"}

# Without a measured scale it is trusted within these limits. They were set on 22 flights with rods of known length: within
# them the scale was right to 2 %, beyond them it was wrong by 4-19 % on every second flight.
SCALE_LIMITS = {"location_m": 1.53, "reprojection_px": 3.0}
SCALE_NOTE = ("The scale may be wrong, and with it the lengths of all seals by the same share; the count is not "
              "affected. Check the scale with rods or with Seals \u2192 Scale before using the sizes.")
SCALE_WRONG = ("The scale of this orthomosaic is wrong by more than the limit, and with it the lengths of all "
               "seals by the same share: use it for the count, not for sizes.")

# A seal is reliably measured only if at least one photo saw it within this angle of the vertical. Set on 140
# seals measured on two successive flights: beyond it the lengths of the same seal differ twice as much.
MAX_VIEW_DEG = 15.0

_MESH_CACHE = {}
_SCALE_CACHE = {}


# =====================================================================
#                              helpers
# =====================================================================
def seal_length_m():
    """Typical seal length set in the 2D plugin (QSettings PV_PL/SealsCPU), else 1.3 m."""
    try:
        QtCore, _ = _qt()
        v = float(QtCore.QSettings("PV_PL", "SealsCPU").value("seal_len_m", SEAL_LEN_DEFAULT))
        return v if 0.2 < v < 10 else SEAL_LEN_DEFAULT
    except Exception:
        return SEAL_LEN_DEFAULT


def level(samples, thr):
    if samples is None:
        return "unknown"
    return "good" if samples >= thr[0] else ("usable" if samples >= thr[1] else "insufficient")


def worst(*levels):
    return max(levels, key=lambda x: ORDER.get(x, 2))


def _meta(obj):
    m = getattr(obj, "meta", None)
    if m is None:
        return {}
    if isinstance(m, dict):
        return dict(m)
    for get in (lambda: {k: m[k] for k in m.keys()}, lambda: dict(m.items())):
        try:
            return get()
        except Exception:
            pass
    return {}


def _enum_int(group, name, fallback):
    try:
        g = getattr(Metashape, group, None)
        v = getattr(g, name, None) if g is not None else None
        v = v if v is not None else getattr(Metashape, name)
        return int(v)
    except Exception:
        return fallback


def chunk_scale(chunk):
    """Metres per internal chunk unit, or None (chunk not referenced/scaled)."""
    try:
        s = chunk.transform.scale
        if s and (chunk.crs is not None or len(getattr(chunk, "scalebars", []) or []) > 0):
            return float(s)
    except Exception:
        pass
    return None


def raster_res_m(asset):
    """Pixel size of an orthomosaic/DEM in metres. Metashape gives it in metres in a geographic CRS too;
    a value below 0.1 mm can only be degrees and is converted at the latitude of the raster."""
    r = float(asset.resolution)
    if r < 1e-4 and _crs_kind(getattr(asset, "crs", None)) == "geographic":
        lat = math.radians((asset.top + asset.bottom) / 2.0)
        r *= 111320.0 * max(0.05, math.cos(lat))
    return r


def _vec(v, n=3):
    return [float(v[i]) for i in range(n)]


def _w(c):
    """Homogeneous weight of a 4D tie point coordinate (1 if 3D)."""
    try:
        w = float(c[3])
        return w if w != 0.0 else 1.0
    except Exception:
        return 1.0


def _regular_cameras(chunk):
    out = []
    kf = None
    try:
        kf = Metashape.Camera.Type.Keyframe
    except Exception:
        pass
    for c in getattr(chunk, "cameras", None) or []:
        if kf is not None and getattr(c, "type", None) == kf:
            continue
        out.append(c)
    return out


def _tie_points(chunk):
    return getattr(chunk, "tie_points", None) or getattr(chunk, "point_cloud", None)


# =====================================================================
#                              photo GSD
# =====================================================================
def photo_gsd(chunk, max_cams=40, max_pts=20000, cone_deg=20.0):
    """Ground sample distance of the photos, m/px.

    Aligned project: for a sample of cameras, the depth of the tie points seen near the optical axis
    times the chunk scale, divided by the calibrated focal length in pixels.
    Not aligned: flight height above the take-off point from the photo metadata (DJI) x pixel size /
    focal length - a rough estimate.
    Returns {"gsd_m", "how", "cameras", "aligned"} (gsd_m None if unknown)."""
    import numpy as np
    cams = _regular_cameras(chunk)
    aligned = [c for c in cams if getattr(c, "transform", None) is not None and getattr(c, "center", None) is not None]
    out = {"gsd_m": None, "how": "", "cameras": len(cams), "aligned": len(aligned)}
    s = chunk_scale(chunk)
    tp = _tie_points(chunk)
    if aligned and s and tp is not None:
        try:
            pts = tp.points
            n = len(pts)
            rnd = random.Random(0)
            idx = rnd.sample(range(n), min(max_pts, n)) if n else []
            P = []
            for i in idx:
                p = pts[i]
                if not getattr(p, "valid", True):
                    continue
                c = p.coord
                w = _w(c)
                P.append([float(c[0]) / w, float(c[1]) / w, float(c[2]) / w])
            P = np.asarray(P, np.float64)
            g = []
            cosmin = math.cos(math.radians(cone_deg))
            for cam in rnd.sample(aligned, min(max_cams, len(aligned))):
                C = np.asarray(_vec(cam.center))
                A = np.asarray(_vec(cam.transform.mulp(Metashape.Vector([0.0, 0.0, 1.0])))) - C
                na = np.linalg.norm(A)
                if na == 0 or len(P) == 0:
                    continue
                a = A / na
                D = P - C
                dist = np.linalg.norm(D, axis=1)
                along = D @ a
                sel = (dist > 0) & (along > cosmin * dist)
                if sel.sum() < 5:
                    continue
                f = _focal_px(cam)
                if not f:
                    continue
                g.append(float(np.median(along[sel])) * s / f)
            if g:
                out.update(gsd_m=float(np.median(g)), how="aligned cameras")
                return out
        except Exception as e:
            print("Seals: photo GSD from tie points failed:", e)
    est = _gsd_from_metadata(cams)
    if est:
        out.update(gsd_m=est, how="estimate from the flight height in the photo metadata")
    return out


def _focal_px(cam):
    try:
        f = float(cam.sensor.calibration.f)
        if f > 0:
            return f
    except Exception:
        pass
    try:
        return float(cam.sensor.focal_length) / float(cam.sensor.pixel_width)
    except Exception:
        return None


def _gsd_from_metadata(cams, n=40):
    vals = []
    for c in cams[:: max(1, len(cams) // n)] if cams else []:
        try:
            m = _meta(c.photo)
            h = None
            for k in ("DJI/RelativeAltitude", "drone-dji:RelativeAltitude", "XMP/RelativeAltitude"):
                if k in m:
                    h = float(str(m[k]).replace("+", ""))
                    break
            fmm, pmm = float(c.sensor.focal_length), float(c.sensor.pixel_width)
            if h and h > 0 and fmm > 0 and pmm > 0:
                vals.append(h * pmm / fmm)
        except Exception:
            continue
    if not vals:
        return None
    vals.sort()
    return vals[len(vals) // 2]


# =====================================================================
#                        depth maps, mesh, rasters
# =====================================================================
def build_info(asset):
    """Depth-map downscale/filter and model source from the asset's processing metadata."""
    m = _meta(asset)
    out = {}
    try:
        out["dm_downscale"] = int(float(m["BuildDepthMaps/downscale"]))
    except Exception:
        pass
    try:
        fm = int(float(m["BuildDepthMaps/filter_mode"]))
        names = {}
        for i, nm in enumerate(("MildFiltering", "ModerateFiltering", "AggressiveFiltering", "NoFiltering")):
            names[_enum_int("FilterMode", nm, i)] = nm.replace("Filtering", "") or "None"
        out["dm_filter"] = names.get(fm, str(fm))
    except Exception:
        pass
    try:
        src = int(float(m["BuildModel/source_data"]))
        known = {_enum_int("DataSource", "DepthMapsData", 6): "depth maps",
                 _enum_int("DataSource", "PointCloudData", 1): "point cloud",
                 _enum_int("DataSource", "TiePointsData", 0): "tie points"}
        out["model_source"] = known.get(src, "data source %d" % src)
    except Exception:
        pass
    return out


def mesh_edge_m(chunk, model, n_faces=2000):
    """Median edge length of the model, m (random faces; cached per model)."""
    key = (getattr(chunk, "key", id(chunk)), getattr(model, "key", id(model)), getattr(model, "label", ""))
    if key in _MESH_CACHE:
        return _MESH_CACHE[key]
    s = chunk_scale(chunk)
    if not s:
        return None
    try:
        F, V = model.faces, model.vertices
        nf = len(F)
        if nf == 0:
            return None
        rnd = random.Random(1)
        L = []
        for i in rnd.sample(range(nf), min(n_faces, nf)):
            f = F[i]
            vi = f.vertices if hasattr(f, "vertices") else f
            p = [_vec(V[int(j)].coord) for j in vi]
            for a, b in ((0, 1), (1, 2), (2, 0)):
                L.append(math.sqrt(sum((p[a][k] - p[b][k]) ** 2 for k in range(3))))
        L.sort()
        r = L[len(L) // 2] * s
    except Exception as e:
        print("Seals: mesh resolution check failed:", e)
        r = None
    _MESH_CACHE[key] = r
    return r


def forget_cache():
    _MESH_CACHE.clear()
    _SCALE_CACHE.clear()


# =====================================================================
#                      can the scale be trusted?
# =====================================================================
def camera_location_error_m(chunk):
    """Total camera location error of the Metashape report, m: RMS distance between the adjusted and the
    recorded (GPS) positions of the photos. None if fewer than 3 aligned photos have recorded positions."""
    T = chunk.transform.matrix
    crs = getattr(chunk, "camera_crs", None) or chunk.crs
    if T is None or crs is None:
        return None
    s, n = 0.0, 0
    for c in _regular_cameras(chunk):
        ref = getattr(c, "reference", None)
        loc = getattr(ref, "location", None)
        if loc is None or not getattr(ref, "enabled", True) or getattr(c, "transform", None) is None:
            continue
        d = _vec(T.mulp(c.center) - crs.unproject(loc))
        s += d[0] ** 2 + d[1] ** 2 + d[2] ** 2
        n += 1
    return math.sqrt(s / n) if n >= 3 else None


def reprojection_error_px(chunk, max_cams=200, max_proj=200):
    """RMS reprojection error of the tie points, px (the "Reprojection error" of the Metashape report),
    estimated on a random sample: every photo counts as many times as it has projections.
    Differs from the report by a few per cent. None without tie points."""
    import numpy as np
    tp = _tie_points(chunk)
    pts = tp.points if tp is not None else None
    n = len(pts) if pts is not None else 0
    if not n:
        return None
    track = np.fromiter((p.track_id for p in pts), np.int64, n)
    order = np.argsort(track) if (np.diff(track) < 0).any() else None
    if order is not None:
        track = track[order]
    cams = [c for c in _regular_cameras(chunk) if getattr(c, "transform", None) is not None]
    rnd = random.Random(2)
    s, w = 0.0, 0.0
    for cam in rnd.sample(cams, min(max_cams, len(cams))):
        try:
            proj = tp.projections[cam]
            k = len(proj)
        except Exception:
            continue
        if not k:
            continue
        q = [proj[i] for i in (rnd.sample(range(k), max_proj) if k > max_proj else range(k))]
        ids = np.array([x.track_id for x in q], np.int64)
        e2 = []
        for x, t, j in zip(q, ids, np.searchsorted(track, ids)):
            if j < n and track[j] == t:
                p = pts[int(order[j] if order is not None else j)]
                if p.valid:
                    e = cam.error(p.coord, x.coord)
                    e2.append(float(e[0]) ** 2 + float(e[1]) ** 2)
        if e2:
            m = k * len(e2) / float(len(q))          # projections of valid points on this photo
            s += m * sum(e2) / len(e2)
            w += m
    return math.sqrt(s / w) if w else None


def known_scale(chunk, stored):
    """The scale kept in the chunk by "Seals/Scale" (stored_scale), judged: {"k", "k_source", "error_percent",
    "ok": True / False / None (does not decide), "text"}."""
    from pvpl import scale as S
    k, src = stored["k"], stored.get("source")
    spread = stored.get("ref_spread") if src == "transfer" else S.rods_spread(k, stored.get("sd"))
    se = 100.0 * stored["se"] / stored["scale"] if src == "transfer" and stored.get("se") and stored.get("scale") else None
    j = S.judge(k, spread, se)
    if j["ok"] is None:                                       # neither the lengths nor a verdict: they would mislead
        what = "the rods on this flight do not decide: they" if src == "rods" else "the check through rocks does not decide: the rods"
        text = ("%s differ by %.1f%% (limit %g%%)" % (what, spread, S.MAX_ROD_SPREAD) if j["why"] == "rods" else
                "the check through rocks does not decide: the scale is known to +-%.1f%% only (limit %g%%)" % (se, S.MAX_SE))
    else:
        text = "lengths %s, %s (limit %g%%)" % (S.length_words(k), {"rods": "by the rods on this flight", "transfer": "checked through rocks"}
                                                .get(src, "by k entered by hand"), S.MAX_ERROR)
    return {"k": k, "k_source": src or "entered", "error_percent": round(j["error"], 2), "ok": j["ok"], "text": text}


def scale_check(chunk):
    """Can the scale of the project be trusted? {"level": good / wrong / unverified / unknown, "text",
    "location_m", "reprojection_px"; "k", "k_source", "error_percent" when the scale has been measured}.
    Cached until the alignment or the stored scale changes."""
    from metashape_plugin.plugin_scale import stored_scale
    stored = stored_scale(chunk)
    cams = [c for c in _regular_cameras(chunk) if getattr(c, "transform", None) is not None]
    tp = _tie_points(chunk)
    try:
        key = (getattr(chunk, "key", id(chunk)), len(cams), len(tp.points) if tp is not None else 0,
               str(chunk.transform.matrix), str(cams[0].transform), str(cams[-1].transform), str(stored))
    except Exception:
        key = None
    if key is not None and key in _SCALE_CACHE:
        return _SCALE_CACHE[key]
    out = {"level": "unknown", "text": "", "location_m": None, "reprojection_px": None}
    for name, f in (("location_m", camera_location_error_m), ("reprojection_px", reprojection_error_px)):
        try:
            v = f(chunk) if cams else None
            out[name] = round(v, 2) if v is not None else None
        except Exception as e:
            print("Seals: scale check failed:", e)
    loc, rep = out["location_m"], out["reprojection_px"]

    def part(what, v, unit, digits, limit):
        return "%s %.*f %s%s" % (what, digits, v, unit, " (limit %g %s)" % (limit, unit) if v > limit else "")
    texts = ([part("camera location error", loc, "m", 2, SCALE_LIMITS["location_m"])] if loc is not None else []) + \
            ([part("reprojection error", rep, "px", 1, SCALE_LIMITS["reprojection_px"])] if rep is not None else [])
    bad = (loc is not None and loc > SCALE_LIMITS["location_m"]) or \
          (rep is not None and rep > SCALE_LIMITS["reprojection_px"])
    if bad:
        out["level"] = "unverified"
    elif loc is not None and rep is not None:
        out["level"] = "good"
    else:
        texts.append("no recorded positions of the photos" if loc is None else "no tie points in the chunk")
    if stored is not None:                                    # a measured scale comes first, whatever the report says
        try:
            known = known_scale(chunk, stored)
            out.update((n, known[n]) for n in ("k", "k_source", "error_percent"))
            if known["ok"] is None:
                texts.append(known["text"])
            else:
                out["level"], texts = "good" if known["ok"] else "wrong", [known["text"]]
        except Exception as e:
            print("Seals: stored scale not read:", e)
    out["text"] = ", ".join(texts)
    if key is not None:
        _SCALE_CACHE[key] = out
    return out


def scale_note(level):
    """What to do about the scale, in words; None when there is nothing to do."""
    return {"unverified": SCALE_NOTE, "wrong": SCALE_WRONG}.get(level)


def pick_scale(checks):
    """One scale check for the blocks of a project (they share one alignment): the one with a measured scale,
    else the first that says anything. None when there is none."""
    found = [s for s in checks if s and s["level"] != "unknown"]
    return next((s for s in found if s.get("k") is not None), found[0] if found else None)


def scale_line(s):
    """The scale check in words, for the result window and summary.txt ("" if there is nothing to say)."""
    if not s or s["level"] == "unknown":
        return ""
    note = scale_note(s["level"])
    return "Scale: %s - %s%s" % (s["text"], WORDS[s["level"]], ".\n" + note if note else "")


# =====================================================================
#                       how the photos saw a seal
# =====================================================================
def view_angles(chunk, xy, crs, max_pts=100000, reach_m=2.0):
    """For points of the orthomosaic (x, y in crs): the angle, degrees, between the vertical and the photo that
    sees the point most nearly from above; None if no photo sees it or the chunk has no 3D surface there.
    The height of a point is that of the nearest vertex of the model (or tie point) within reach_m."""
    import numpy as np
    cams = [c for c in _regular_cameras(chunk) if getattr(c, "enabled", True) and getattr(c, "transform", None) is not None
            and getattr(c, "center", None) is not None and getattr(c, "sensor", None) is not None]
    if not len(xy) or not cams or chunk.crs is None:
        return [None] * len(xy)
    T = chunk.transform.matrix
    Ti = T.inv()
    rnd = random.Random(1)
    model, tp = getattr(chunk, "model", None), _tie_points(chunk)
    if model is not None:
        V = model.vertices
        P = [_vec(V[i].coord) for i in rnd.sample(range(len(V)), min(max_pts, len(V)))]
    elif tp is not None:
        pts = tp.points
        P = [[v / _w(p.coord) for v in _vec(p.coord)] for p in
             (pts[i] for i in rnd.sample(range(len(pts)), min(max_pts, len(pts)))) if p.valid]
    else:
        return [None] * len(xy)
    to = Metashape.CoordinateSystem.transform
    Q = np.array([_vec(to(chunk.crs.project(T.mulp(Metashape.Vector(p))), chunk.crs, crs), 2) for p in P])
    lat = float(np.mean([y for _, y in xy]))
    m = (111320.0 * max(0.05, math.cos(math.radians(lat))), 110540.0) if _crs_kind(crs) == "geographic" else (1.0, 1.0)
    C = np.array([_vec(c.center) for c in cams])
    out = []
    for x, y in xy:
        d2 = ((Q[:, 0] - x) * m[0]) ** 2 + ((Q[:, 1] - y) * m[1]) ** 2
        i = int(d2.argmin())
        if d2[i] > reach_m ** 2:
            out.append(None)
            continue
        p = Metashape.Vector(P[i])
        up = np.array(_vec(Ti.mulv(chunk.crs.localframe(T.mulp(p)).inv().mulv(Metashape.Vector([0.0, 0.0, 1.0])))))
        r = C - np.array(P[i])
        a = np.degrees(np.arccos(np.clip(r @ up / (np.linalg.norm(r, axis=1) * np.linalg.norm(up)), -1.0, 1.0)))
        best = None
        for k in np.argsort(a):                              # from the photo most nearly above the seal
            if a[k] >= 90:
                break
            if _in_frame(cams[int(k)], p):
                best = round(float(a[k]), 1)
                break
        out.append(best)
    return out


def _in_frame(cam, p):
    """Is the point (chunk coordinates) inside the frame of the photo?"""
    s, v = cam.sensor, cam.transform.inv().mulp(p)
    f = _focal_px(cam)
    if v.z <= 0 or not f:
        return False
    if math.hypot(v.x, v.y) / v.z > 1.15 * math.hypot(s.width, s.height) / 2.0 / f:   # lens model is not valid there
        return False
    q = cam.project(p)
    return q is not None and 0 <= q.x < s.width and 0 <= q.y < s.height


# =====================================================================
#                                report
# =====================================================================
class Report(object):
    """rows: [(what, value text, level)], level2d / level3d, notes."""

    def __init__(self, seal_len):
        self.seal_len = seal_len
        self.rows, self.notes = [], []
        self.level2d = self.level3d = "unknown"
        self.has2d = self.has3d = True
        self.gsd_m = None
        self.dm_downscale = None
        self.scale = None

    def html(self, short=False):
        def tag(lv):
            return '<b style="color:%s">%s</b>' % (COLORS[lv], WORDS[lv])
        parts = (["For 2D detection: %s" % tag(self.level2d)] if self.has2d else []) + \
                (["For 3D measurements: %s" % tag(self.level3d)] if self.has3d else [])
        head = " &nbsp;&nbsp; ".join(parts) + " &nbsp; (typical seal %.2f m)" % self.seal_len
        if short:
            rows = [r for r in self.rows if r[2] != "good"]
        else:
            rows = self.rows
        lines = ["%s: %s - %s" % (w, v, '<span style="color:%s">%s</span>' % (COLORS[lv], WORDS[lv]))
                 for w, v, lv in rows]
        return "<br>".join([head] + lines + ["<i>%s</i>" % n for n in self.notes])

    def text(self):
        parts = (["for 2D detection: %s" % WORDS[self.level2d]] if self.has2d else []) + \
                (["for 3D measurements: %s" % WORDS[self.level3d]] if self.has3d else [])
        head = "; ".join(parts) + "  (typical seal %.2f m)" % self.seal_len
        out = [head[:1].upper() + head[1:]]
        out += ["  %s: %s - %s" % (w, v, WORDS[lv]) for w, v, lv in self.rows]
        out += ["  " + n for n in self.notes]
        return "\n".join(out)


def _per_seal(L, r):
    return L / r if r and r > 0 else None


def check(chunk, seal_len=None, surface=None, need3d=True, need2d=True):
    """Resolution report of the chunk.

    surface: ("model", model) / ("dem", dem) for 3D; None -> the active model, else the active DEM."""
    L = float(seal_len or seal_length_m())
    rep = Report(L)
    rep.has2d, rep.has3d = need2d, need3d
    g = photo_gsd(chunk)
    rep.gsd_m = g["gsd_m"]
    if g["cameras"] == 0:
        rep.rows.append(("Photos", "none in the chunk", "missing"))
    elif g["gsd_m"] is None:
        rep.rows.append(("Photos", "%d, aligned %d; resolution unknown (project not referenced?)"
                         % (g["cameras"], g["aligned"]), "unknown"))
    else:
        n = _per_seal(L, g["gsd_m"])
        rep.rows.append(("Photos", "%.2f cm/px = %d px per seal (%s); aligned %d of %d"
                         % (g["gsd_m"] * 100, n, g["how"], g["aligned"], g["cameras"]),
                         level(n, THR["photo3d"])))
        if g["cameras"] and g["aligned"] < 0.9 * g["cameras"] and g["aligned"] > 0:
            rep.notes.append("%d photos are not aligned - holes in the model are likely."
                             % (g["cameras"] - g["aligned"]))

    # ---------- scale
    if g["aligned"]:
        s = rep.scale = scale_check(chunk)
        rep.rows.append(("Scale", s["text"], s["level"]))
        if scale_note(s["level"]):
            rep.notes.append(scale_note(s["level"]))

    # ---------- 3D
    if need3d:
        kind, obj = surface if surface else (None, None)
        if obj is None:
            if getattr(chunk, "model", None) is not None:
                kind, obj = "model", chunk.model
            elif getattr(chunk, "elevation", None) is not None:
                kind, obj = "dem", chunk.elevation
        lv_photo = "unknown"
        if kind == "model":
            bi = build_info(obj)
            ds = bi.get("dm_downscale")
            rep.dm_downscale = ds
            if g["gsd_m"] and ds:
                eff = g["gsd_m"] * ds
                n = _per_seal(L, eff)
                lv_photo = level(n, THR["photo3d"])
                rep.rows.append(("Depth maps", "%s (x%d): %.2f cm/px = %d px per seal%s"
                                 % (DM_NAMES.get(ds, "downscale %d" % ds), ds, eff * 100, n,
                                    ", filter %s" % bi["dm_filter"] if bi.get("dm_filter") else ""), lv_photo))
                if bi.get("dm_filter") == "Aggressive":
                    rep.notes.append("Depth maps with Aggressive filtering smooth small objects; Mild is better "
                                     "for seals.")
            elif g["gsd_m"]:
                lv_photo = level(_per_seal(L, g["gsd_m"]), THR["photo3d"])
            e = mesh_edge_m(chunk, obj)
            src = bi.get("model_source")
            name = getattr(obj, "label", "") or "model"
            if e is None:
                lv_s = "unknown"
                rep.rows.append(("Mesh \"%s\"" % name, "edge length unknown", lv_s))
            else:
                n = _per_seal(L, e)
                lv_s = level(n, THR["mesh3d"])
                rep.rows.append(("Mesh \"%s\"" % name, "edges %.1f cm = %d per seal%s"
                                 % (e * 100, n, ", from %s" % src if src else ""), lv_s))
            if src == "tie points":
                lv_s = "insufficient"
                rep.notes.append("The mesh is built from tie points - too coarse for 3D; build it from depth maps.")
            rep.level3d = worst(lv_s, lv_photo) if lv_photo != "unknown" else lv_s
        elif kind == "dem":
            try:
                r = raster_res_m(obj)
                n = _per_seal(L, r)
                lv_s = level(n, THR["dem3d"])
                rep.rows.append(("DEM \"%s\"" % (getattr(obj, "label", "") or "DEM"),
                                 "%.1f cm/px = %d px per seal" % (r * 100, n), lv_s))
            except Exception:
                lv_s = "unknown"
            if g["gsd_m"]:
                lv_photo = level(_per_seal(L, g["gsd_m"]), THR["photo3d"])
            rep.level3d = worst(lv_s, lv_photo) if lv_photo != "unknown" else lv_s
        else:
            rep.rows.append(("3D surface", "no model and no DEM", "missing"))
            rep.level3d = "missing"
            if g["gsd_m"]:
                n = _per_seal(L, g["gsd_m"])
                if level(n, THR["photo3d"]) == "insufficient":
                    rep.notes.append("Even Ultra depth maps would be too coarse: %.2f cm/px photos." % (g["gsd_m"] * 100))

    # ---------- 2D
    if need2d:
        o = getattr(chunk, "orthomosaic", None)
        if o is None:
            rep.rows.append(("Orthomosaic", "none", "missing"))
            rep.level2d = "missing"
        else:
            try:
                r = raster_res_m(o)
                n = _per_seal(L, r)
                rep.level2d = level(n, THR["ortho2d"])
                rep.rows.append(("Orthomosaic", "%.2f cm/px = %d px per seal" % (r * 100, n), rep.level2d))
                if g["gsd_m"] and r > 1.4 * g["gsd_m"]:
                    rep.notes.append("The orthomosaic (%.2f cm/px) is coarser than the photos (%.2f cm/px); "
                                     "at the photo resolution the seals would be sharper."
                                     % (r * 100, g["gsd_m"] * 100))
            except Exception:
                rep.level2d = "unknown"
    return rep


def check_blocks(chunks, seal_len=None, need2d=True, need3d=True, surface_of=None):
    """Resolution of several block chunks: (html, text, [(chunk label, "2D"/"3D")] where insufficient).
    surface_of(chunk) -> ("model", m) / ("dem", d) / None (the active model or DEM)."""
    L = float(seal_len or seal_length_m())

    def tag(lv):
        return '<b style="color:%s">%s</b>' % (COLORS[lv], WORDS[lv])
    html, text, bad = [], [], []
    for ch in chunks:
        rep = check(ch, L, surface=surface_of(ch) if surface_of else None, need2d=need2d, need3d=need3d)
        parts_h, parts_t = [], []
        if need2d:
            parts_h.append("2D %s" % tag(rep.level2d)); parts_t.append("2D %s" % WORDS[rep.level2d])
            if rep.level2d in ("insufficient", "missing"):
                bad.append((ch.label, "2D"))
        if need3d:
            parts_h.append("3D %s" % tag(rep.level3d)); parts_t.append("3D %s" % WORDS[rep.level3d])
            if rep.level3d in ("insufficient", "missing"):
                bad.append((ch.label, "3D"))
        html.append("%s: %s" % (ch.label, ", ".join(parts_h)))
        text.append("  %s: %s" % (ch.label, ", ".join(parts_t)))
    s = pick_scale(map(scale_check, chunks))
    if s:
        html.append("Scale: %s - %s" % (s["text"], tag(s["level"])))
        text.append("  Scale: %s - %s" % (s["text"], WORDS[s["level"]]))
        note = scale_note(s["level"])
        if note:
            html.append("<i>%s</i>" % note)
            text.append("  " + note)
    head = "%d blocks (typical seal %.2f m)" % (len(chunks), L)
    return "<i>%s</i><br>%s" % (head, "<br>".join(html)), head + "\n" + "\n".join(text), bad
