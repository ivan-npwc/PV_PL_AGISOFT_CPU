# -*- coding: utf-8 -*-
"""
Seals Scale - Agisoft Metashape Professional plugin: the scale of an orthomosaic checked through fixed
ground features (rocks).

k = length on the orthomosaic / true length. A flight with rods of known length gives k of its own
orthomosaic. The chunk of that flight is saved as a scale reference: its picture, the relief of the site
and k. Any other flight of the same site is then compared with the reference: the same rocks are found on
both orthomosaics and shown in pairs on a page in the browser, where a person checks and moves them. The
ratio of the distances between the checked points is the scale of the pair, and
k of the flight = k of the reference x scale. One flight with rods serves a site for years, provided that its
rods agree with each other. The other windows judge the scale of the project by the k stored here.

The orthomosaic and the relief are read straight from the project through a temporary export; nothing in
the project is rebuilt. The page is served from this computer only (127.0.0.1) by scale_server.py.

Output: the folder of the check (page, control points, scale.csv, summary.txt) next to the project, and
k of the flight in the chunk (meta "Seals/scale_k"). Sizes measured by the 2D and 3D plugins are not changed.

Menu: "Seals/Scale: transfer scale from a flight with rods..."
"""
import csv
import datetime
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

from metashape_plugin.common import (Cancelled, Metashape, _call_kw, _crs_kind, _enum, _group_key, _qt,
                                     _read_world_file, _shape_polygon, _transform_xy, check_deps, dspin,
                                     exec_dialog, load_opts, main_window, make_progress, message, open_folder,
                                     reload_code, results_dir, save_opts, show_results, write_text)

MENU = "Seals/Scale: transfer scale from a flight with rods..."
APP = "SealsScale"
UI_DEFAULTS = {"mode": "check", "ref_dir": "", "rod_len_m": 1.0, "k_entered": 1.0, "res_cm": 2.0,
               "page_lang": "", "page_opened": 0}
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE_DIR = os.path.join(HERE, "scale_page")
META_K, META_INFO = "Seals/scale_k", "Seals/scale_info"
MAX_PIXELS = 160e6                 # larger pictures are exported coarser
DEM_PER_PICTURE = 2.5              # cell of the height grid = this many picture pixels (5 cm at 2 cm/px)
N_FIRST = 12                       # control points shown first
ROD_NEAR = 10                      # a rod lies on a part of the site when a control point is within this, m
REF_FILE, SESSION_FILE, RESULT_FILE = "reference.json", "session.json", "result.json"
REF_ITEMS = ("tiles", "features.npz", "mask.png", REF_FILE)


# =====================================================================
#                      chunk: names, stored scale
# =====================================================================
def meta_get(obj, key):
    try:
        v = obj.meta[key]
        return v if v not in (None, "") else None
    except Exception:
        return None


def meta_set(obj, key, val):
    try:
        obj.meta[key] = str(val)
        return True
    except Exception:
        return False


def stored_scale(chunk):
    """k kept in the chunk by an earlier run: {"k", "source", ...} or None."""
    try:
        k = float(meta_get(chunk, META_K))
    except (TypeError, ValueError):
        return None
    try:
        info = json.loads(meta_get(chunk, META_INFO) or "{}")
    except ValueError:
        info = {}
    return dict(info, k=k)


def chunk_title(chunk, project=None):
    """Name of the flight for the page and the tables: project file name, plus the chunk when it tells more."""
    path = Metashape.app.document.path if project is None else project
    stem = os.path.splitext(os.path.basename(path or ""))[0]
    label = (chunk.label or "").strip()
    if not stem:
        return label or "chunk"
    if label and label != stem and not re.match(r"^Chunk \d+$", label):
        return "%s / %s" % (stem, label)
    return stem


def flight_date(chunk):
    """Date of the photos (YYYY-MM-DD) or ''."""
    for cam in list(chunk.cameras)[:5]:
        try:
            d = cam.photo.meta["Exif/DateTime"]
            if d and re.match(r"^\d{4}\D\d{2}\D\d{2}", d):
                return "%s-%s-%s" % (d[0:4], d[5:7], d[8:10])
        except Exception:
            continue
    return ""


# =====================================================================
#                 picture and relief read from the project
# =====================================================================
def export_crs(chunk):
    """Metric map projection the picture is exported in: the UTM zone of the site (WGS 84).
    None for an orthomosaic without map coordinates: it is then used in its own units."""
    o = chunk.orthomosaic
    if _crs_kind(o.crs) not in ("geographic", "projected"):
        return None
    wgs = Metashape.CoordinateSystem("EPSG::4326")
    lon, lat = _transform_xy([((o.left + o.right) / 2.0, (o.top + o.bottom) / 2.0)], o.crs, wgs)[0]
    zone = int((lon + 180.0) // 6.0) % 60 + 1
    return "EPSG::%d" % ((32600 if lat >= 0 else 32700) + zone)


def plan_resolution(chunk, crs, res):
    """Pixel size of the exported picture: not finer than the orthomosaic itself, and coarser when the site
    is so large that the picture would not fit in memory. Returns (pixel size, width, height) in metres."""
    o = chunk.orthomosaic
    cs = [(o.left, o.top), (o.right, o.top), (o.right, o.bottom), (o.left, o.bottom)]
    if crs is not None:
        cs = _transform_xy(cs, o.crs, Metashape.CoordinateSystem(crs))
    w = max(c[0] for c in cs) - min(c[0] for c in cs)
    h = max(c[1] for c in cs) - min(c[1] for c in cs)
    native = math.sqrt(w * h / max(1.0, float(o.width) * float(o.height)))
    res = max(float(res), native)
    if w * h / res ** 2 > MAX_PIXELS:
        res = math.sqrt(w * h / MAX_PIXELS)
    return math.ceil(res * 1e4 - 1e-6) / 1e4, w, h


def _export_raster(chunk, path, source, crs, res, log, **extra):
    kw = dict(path=path, source_data=_enum("DataSource", source), save_world=True, clip_to_boundary=False,
              split_in_blocks=False, resolution=res, **extra)
    fmt = _enum("ImageFormat", "ImageFormatTIFF")
    if fmt is not None:
        kw["image_format"] = fmt
    if crs is not None:
        proj = Metashape.OrthoProjection()
        proj.crs = Metashape.CoordinateSystem(crs)
        kw["projection"] = proj
    _call_kw(chunk.exportRaster, kw, required=("path", "source_data", "projection", "resolution"), log=log)
    wf = _read_world_file(path)
    if wf is None:
        raise RuntimeError("Metashape wrote no world file for the exported raster.")
    A, D, B, E, C, F = wf
    if abs(D) > 1e-9 * abs(A) or abs(B) > 1e-9 * abs(A) or abs(A + E) > 1e-6 * abs(A):
        raise RuntimeError("The exported raster is turned or has unequal pixel sides: it cannot be used.")
    return C - A / 2.0, F - E / 2.0, A            # outer corner of the top left pixel, pixel size


def read_picture(chunk, crs, res, tmp, log=print):
    """Orthomosaic of the chunk as one picture. Returns (BGR uint8, mask uint8, x0, y1, pixel size)."""
    import cv2
    import numpy as np
    path = os.path.join(tmp, "picture.tif")
    x0, y1, r = _export_raster(chunk, path, "OrthomosaicData", crs, res, log, save_alpha=True,
                               white_background=False)
    im = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    os.remove(path)
    if im is None:
        raise RuntimeError("The exported orthomosaic could not be read.")
    if im.dtype != np.uint8:
        im = cv2.normalize(im, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    if im.ndim == 2:
        im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    if im.shape[2] == 4:
        mask = (im[:, :, 3] > 0).astype(np.uint8) * 255
    else:
        mask = (im.max(2) > 0).astype(np.uint8) * 255
    bgr = np.ascontiguousarray(im[:, :, :3])
    del im
    return bgr, mask, x0, y1, r


def _image_plane(img):
    """First channel of a Metashape.Image as float32 (h, w)."""
    import numpy as np
    dt = {"F32": np.float32, "F16": np.float16, "U16": np.uint16, "U8": np.uint8}[img.data_type]
    a = np.frombuffer(img.tostring(), dtype=dt).reshape(img.height, img.width, img.cn)
    return a[:, :, 0].astype(np.float32)


def _heights_from_model(chunk, crs, x0, y1, gw, gh, res, step=None):
    """Height grid of the 3D model on the grid of the picture (cells of `res` metres, corner x0, y1).
    The model is rendered as depth pictures from cameras looking straight down from high above; every
    pixel is put back to 3D and dropped into its cell. Nothing is built or kept in the project."""
    import numpy as np
    md = chunk.model
    T = chunk.transform.matrix
    s = float(chunk.transform.scale or 1.0)
    ccrs = chunk.crs
    on_map = crs is not None and _crs_kind(ccrs) in ("geographic", "projected")
    mv = md.vertices
    nv = len(mv)
    vs = np.array([list(T.mulp(mv[k].coord)) for k in range(0, nv, max(1, nv // 3000))], np.float64)
    if on_map:                                   # local frame at the site: x east, y north, z up, metres
        M = ccrs.localframe(Metashape.Vector([float(v) for v in np.median(vs, axis=0)]))
        pcrs = Metashape.CoordinateSystem(crs)

        def to_local(E, N):
            g = Metashape.CoordinateSystem.transform(Metashape.Vector([E, N, 0.0]), pcrs, ccrs)
            p = M.mulp(ccrs.unproject(g))
            return p.x, p.y
    else:
        M = Metashape.Matrix([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])

        def to_local(E, N):
            return E, N
    L = M * T
    Linv = L.inv()
    h0 = float(np.median([M.mulp(Metashape.Vector([float(a) for a in v])).z for v in vs]))
    x1, y0 = x0 + gw * res, y1 - gh * res
    G = np.array([(E, N) for E in np.linspace(x0, x1, 3) for N in np.linspace(y0, y1, 3)])
    gm = G.mean(0)
    Lc = np.array([to_local(float(E), float(N)) for E, N in G])
    A = np.linalg.lstsq(np.c_[G - gm, np.ones(9)], Lc, rcond=None)[0]          # map -> local
    Bm = np.linalg.lstsq(np.c_[Lc, np.ones(9)], G - gm, rcond=None)[0]         # local -> map (minus gm)
    Rg = np.array([[L[r, k] for k in range(3)] for r in range(3)], np.float64) / s
    Rcam = Rg.T @ np.diag([1.0, -1.0, -1.0])     # camera axes in the chunk: x east, y south, looking down
    TS = 4096
    F = 8000.0                                   # focal length, px: a pixel on the ground = one grid cell
    HC = F * res                                 # camera height above the ground, m
    cal = Metashape.Calibration()
    cal.width = cal.height = TS
    cal.f = F
    u = ((np.arange(TS) + 0.5 - TS / 2.0) / F).astype(np.float32)
    uu, vv = np.meshgrid(u, u)
    Z = np.full((gh, gw), np.nan, np.float32)
    span = TS * res * 0.92
    cxs, cys = np.arange(x0 + span / 2, x1 + span / 2, span), np.arange(y0 + span / 2, y1 + span / 2, span)
    ex, ey = float(Bm[2, 0] + gm[0] - x0), float(y1 - Bm[2, 1] - gm[1])
    n = 0
    for tx in cxs:
        for ty in cys:
            n += 1
            if step is not None:
                step(n / float(len(cxs) * len(cys)))
            lx, ly = np.r_[tx - gm[0], ty - gm[1], 1.0] @ A
            pos = Linv.mulp(Metashape.Vector([float(lx), float(ly), h0 + HC]))
            C = Metashape.Matrix([[Rcam[0, 0], Rcam[0, 1], Rcam[0, 2], pos.x],
                                  [Rcam[1, 0], Rcam[1, 1], Rcam[1, 2], pos.y],
                                  [Rcam[2, 0], Rcam[2, 1], Rcam[2, 2], pos.z], [0, 0, 0, 1]])
            try:
                img = md.renderDepth(C, cal, cull_faces=False, add_alpha=False)
            except TypeError:
                img = md.renderDepth(C, cal)
            dz = _image_plane(img) * np.float32(s)            # distance along the camera axis, m
            ok = dz > 1.0
            if not ok.any():
                continue
            px, py = np.float32(lx) + uu * dz, np.float32(ly) - vv * dz
            col = np.floor((px * np.float32(Bm[0, 0]) + py * np.float32(Bm[1, 0]) + np.float32(ex)) / res).astype(np.int32)
            row = np.floor((np.float32(ey) - px * np.float32(Bm[0, 1]) - py * np.float32(Bm[1, 1])) / res).astype(np.int32)
            ok &= (col >= 0) & (col < gw) & (row >= 0) & (row < gh)
            Z[row[ok], col[ok]] = (np.float32(h0 + HC) - dz)[ok]
    return Z


def _heights_from_dem(chunk, crs, x0, y1, gw, gh, res, tmp, log=print):
    """Height grid from the DEM of the chunk, put on the grid of the picture."""
    import cv2
    import numpy as np
    path = os.path.join(tmp, "dem.tif")
    X0, Y1, r = _export_raster(chunk, path, "ElevationData", crs, res, log, nodata_value=-32767.0)
    z = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    os.remove(path)
    if z is None:
        raise RuntimeError("the exported DEM could not be read")
    z = z.astype(np.float32)
    if z.ndim == 3:
        z = z[:, :, 0]
    z[(z < -30000) | ~np.isfinite(z)] = np.nan
    f = res / r
    Mx = np.float32([[f, 0, (x0 - X0) / r + 0.5 * f - 0.5], [0, f, (Y1 - y1) / r + 0.5 * f - 0.5]])
    return cv2.warpAffine(z, Mx, (gw, gh), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=float("nan"))


def surface_note(chunk):
    """What the relief will be read from: ('model' | 'dem' | None, text for the window)."""
    md = getattr(chunk, "model", None)
    try:
        if md is not None and len(md.faces) > 0 and chunk.transform.matrix is not None:
            return "model", "relief from the 3D model"
    except Exception:
        pass
    if getattr(chunk, "elevation", None) is not None:
        return "dem", "relief from the DEM"
    return None, "no 3D model and no DEM: control points are searched on the picture only"


def height_grid(chunk, crs, x0, y1, W, H, res, tmp, step=None, log=print):
    """Height grid under the picture: from the 3D model, else from the DEM. Returns (Z or None, source, cell)."""
    import numpy as np
    cell = res * DEM_PER_PICTURE
    gw, gh = int(math.ceil(W * res / cell)), int(math.ceil(H * res / cell))
    kind, _ = surface_note(chunk)
    Z = src = None
    if kind == "model":
        try:
            Z, src = _heights_from_model(chunk, crs, x0, y1, gw, gh, cell, step), "3D model"
        except Cancelled:
            raise
        except Exception as e:
            log("Seals Scale: relief not read from the 3D model (%s)" % e)
            Z = None
    if Z is None and getattr(chunk, "elevation", None) is not None:
        try:
            Z, src = _heights_from_dem(chunk, crs, x0, y1, gw, gh, cell, tmp, log), "DEM"
        except Exception as e:
            log("Seals Scale: relief not read from the DEM (%s)" % e)
            Z = None
    if Z is not None and np.isfinite(Z).mean() < 0.01:
        log("Seals Scale: the %s does not cover the orthomosaic - no relief." % src)
        Z = None
    return Z, (src if Z is not None else None), cell


# =====================================================================
#                       shapes: rods, seals
# =====================================================================
def _shape_line(sh):
    """Vertices of a polyline shape as [(x, y), ...] in shapes CRS, or None."""
    try:
        g = sh.geometry
        if g is None:
            raise AttributeError
        t = str(g.type)
        if "LineString" not in t or "Multi" in t:
            return None
        pts = [(float(v[0]), float(v[1])) for v in g.coordinates]
    except Exception:
        try:  # Metashape 1.6-1.7
            if "Polyline" not in str(sh.type):
                return None
            pts = [(float(v[0]), float(v[1])) for v in sh.vertices]
        except Exception:
            return None
    return pts if len(pts) >= 2 else None


ROD_WORDS = ("rod", "рейк", "ruler", "линейк", "pole", "scale")


def rod_name(label):
    """The layer is named as a layer of rods."""
    low = (label or "").lower()
    return any(w in low for w in ROD_WORDS)


def line_layers(chunk):
    """[(group or None, label, number of lines)] for shape layers that hold polylines: layers named as
    rods first, then the newest. The line layers of the 3D plugin ("Seals 3D ...") are left out."""
    if chunk.shapes is None:
        return []
    cnt, grp = {}, {}
    for sh in chunk.shapes:
        if _shape_line(sh) is None:
            continue
        if sh.group is not None and (sh.group.label or "").startswith("Seals 3D"):
            continue
        k = _group_key(sh.group)
        cnt[k] = cnt.get(k, 0) + 1
        grp[k] = sh.group
    out = [(grp[k], grp[k].label if grp[k] is not None else "(no layer)", n) for k, n in cnt.items()]
    out.sort(key=lambda t: (not rod_name(t[1]), -getattr(t[0], "key", -1) if t[0] is not None else 1))
    return out


def _label_length(label):
    """True length written as the name of a line: '0.96', '0,96', '0.96 m', '96 cm'. A whole number without
    a unit ('12') is the number of the line, not a length. None for any other name."""
    m = re.match(r"^\s*(\d+)([.,]\d+)?\s*(m|м|cm|см)?\.?\s*$", (label or "").lower())
    if not m or (m.group(2) is None and m.group(3) is None):
        return None
    v = float(m.group(1) + (m.group(2) or "").replace(",", "."))
    if m.group(3) in ("cm", "см"):
        v /= 100.0
    return v if 0.05 <= v <= 50 else None


def _rod_ends(out, src, on_map, crs):
    """Ends of the rods in the coordinates of the exported picture (key "ends"), where they can be told."""
    if on_map != (crs is not None):
        for rd in out:
            rd["ends"] = None
        return out
    if on_map and out:
        flat = _transform_xy([p for rd in out for p in rd["ends"]], src, Metashape.CoordinateSystem(crs))
        for i, rd in enumerate(out):
            rd["ends"] = [flat[2 * i], flat[2 * i + 1]]
    return out


def rods_in_bars(chunk, default_len, crs=None):
    """Rods given as scale bars between two markers put on the ends of each rod:
    [{"label", "true_m", "measured_m", "ends"}]. The measured length is the horizontal distance between the
    two markers, as the rod is seen on the orthomosaic. The true length is the distance of the scale bar in
    the Reference pane; a scale bar without it has `default_len`. crs: projection of the exported picture."""
    T = chunk.transform.matrix
    if T is None:
        return []
    ccrs = chunk.crs
    on_map = _crs_kind(ccrs) in ("geographic", "projected")
    out = []
    for b in chunk.scalebars:
        try:
            p0, p1 = getattr(b.point0, "position", None), getattr(b.point1, "position", None)
            if p0 is None or p1 is None:
                continue
            g0, g1 = T.mulp(p0), T.mulp(p1)
            if on_map:
                a, c = ccrs.project(g0), ccrs.project(g1)
                L = (ccrs.unproject(Metashape.Vector([c.x, c.y, 0.0]))
                     - ccrs.unproject(Metashape.Vector([a.x, a.y, 0.0]))).norm()
                ends = [(a.x, a.y), (c.x, c.y)]
            else:
                L = math.hypot(g1.x - g0.x, g1.y - g0.y)
                ends = [(g0.x, g0.y), (g1.x, g1.y)]
            true = getattr(b.reference, "distance", None) or float(default_len)
        except Exception:
            continue
        if L > 0 and true > 0:
            out.append({"label": b.label or "", "true_m": round(float(true), 4), "measured_m": round(L, 4),
                        "ends": ends})
    return _rod_ends(out, ccrs, on_map, crs)


def rods_in_layer(chunk, group, default_len, crs=None):
    """Rods drawn as lines on the orthomosaic: [{"label", "true_m", "measured_m", "ends"}]. The length of a
    line is its horizontal length in true metres (taken through geocentric coordinates, so that no map
    projection stretches it). A line whose name is a length ('0.96') has that true length; the others have
    `default_len`. crs: projection of the exported picture."""
    shapes = chunk.shapes
    if shapes is None:
        return []
    scrs = shapes.crs if shapes.crs is not None else chunk.crs
    on_map = _crs_kind(scrs) in ("geographic", "projected")
    gk, out = _group_key(group), []
    for sh in shapes:
        if _group_key(sh.group) != gk:
            continue
        pts = _shape_line(sh)
        if pts is None:
            continue
        if on_map:
            g = [scrs.unproject(Metashape.Vector([x, y, 0.0])) for x, y in pts]
            L = sum((b - a).norm() for a, b in zip(g[:-1], g[1:]))
        else:
            L = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts[:-1], pts[1:]))
        true = _label_length(sh.label) or float(default_len)
        if L > 0 and true > 0:
            out.append({"label": sh.label or "", "true_m": round(true, 4), "measured_m": round(L, 4),
                        "ends": [pts[0], pts[-1]]})
    return _rod_ends(out, scrs, on_map, crs)


def seal_points(chunk, crs, x0, y1, res, W, H):
    """Centres of the seals of the newest "Seals ..." layer as picture pixels: shown on the page as
    circles, so that control points are not put on animals."""
    shapes = chunk.shapes
    if shapes is None:
        return []
    layers = {}
    for sh in shapes:
        g = sh.group
        lab = g.label if g is not None else ""
        if not lab.startswith("Seals") or "3D" in lab or "coarse" in lab.lower():
            continue
        p = _shape_polygon(sh)
        if p is None:
            continue
        layers.setdefault(_group_key(g), (g, []))[1].append((sum(x for x, _ in p) / len(p),
                                                             sum(y for _, y in p) / len(p)))
    if not layers:
        return []
    _, cs = max(layers.values(), key=lambda t: getattr(t[0], "key", 0))
    cs = cs[:5000]
    if crs is not None:
        cs = _transform_xy(cs, shapes.crs if shapes.crs is not None else chunk.crs, Metashape.CoordinateSystem(crs))
    out = []
    for x, y in cs:
        px, py = (x - x0) / res, (y1 - y) / res
        if 0 <= px <= W and 0 <= py <= H:
            out.append([int(round(px)), int(round(py))])
    return out


# =====================================================================
#          one flight: picture, relief, features, page tiles
# =====================================================================
def prepare(chunk, crs, res, tiles_dir, step, log=print):
    """Everything of one flight: picture tiles for the page and features for the matching.
    step(fraction 0..1, text) shows the progress and raises Cancelled when the user stops."""
    import cv2
    from pvpl import scale as S
    tmp = tempfile.mkdtemp(prefix="pvpl_scale_")
    try:
        step(0.0, "Reading the orthomosaic\n(Metashape shows its own export window)")
        bgr, mask, x0, y1, res = read_picture(chunk, crs, res, tmp, log)
        H, W = mask.shape
        bgr[mask == 0] = S.FILL
        step(0.30, "Searching features on the picture (%d x %d px)" % (W, H))
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        feats = [S.picture_features(gray, mask, res, x0, y1, lambda f: step(0.30 + 0.15 * f, None))]
        del gray
        step(0.45, "Writing the picture for the check page")
        o_levels, top = S.write_pyramid(bgr, mask, os.path.join(tiles_dir, "o"), 0, 88, 85,
                                        lambda f: step(0.45 + 0.10 * f, None))
        del bgr
        shape1 = S.level1_shape(H, W)
        del mask
        step(0.55, "Reading the relief of the site")
        Z, src, cell = height_grid(chunk, crs, x0, y1, W, H, res, tmp, lambda f: step(0.55 + 0.25 * f, None), log)
        r_levels = []
        if Z is not None:
            step(0.80, "Searching features on the relief")
            feats += S.relief_features(Z, cell, x0, y1, lambda f: step(0.80 + 0.12 * f, None))
            sh, om = S.shaded_relief(Z, cell, res, shape1)
            r_levels, _ = S.write_pyramid(sh, om, os.path.join(tiles_dir, "r"), 1, 80, 80)
        else:
            import numpy as np
            feats += [(np.zeros((0, 2)), np.zeros((0, 128), np.uint8))] * 2
        step(0.95, "Reading the seal layer")
        try:
            seals = seal_points(chunk, crs, x0, y1, res, W, H)
        except Exception as e:
            log("Seals Scale: seal layer not read (%s)" % e)
            seals = []
        step(1.0, None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"W": int(W), "H": int(H), "res": float(res), "x0": float(x0), "y1": float(y1), "crs": crs,
            "feats": feats, "o": o_levels, "r": r_levels, "mask": top,
            "mask_cell": float(res * 2 ** o_levels[-1]["l"]), "surface": src, "dem_cell": float(cell),
            "sealpts": seals}


def _page_node(tile_id, side, title, sub="", k=None):
    nd = {"id": tile_id, "W": side["W"], "H": side["H"], "res": round(side["res"], 6), "o": side["o"],
          "r": side["r"], "title": title, "sub": sub}
    if side.get("sealpts"):
        nd["sealpts"] = side["sealpts"]
    if side.get("rodpx"):
        nd["rods"] = side["rodpx"]
    if k:
        nd["k"] = round(float(k["k"]), 5)
        if k.get("source") == "rods" and k.get("n"):
            nd["nrods"] = int(k["n"])
            nd["sd"] = round(float(k["sd"]), 4) if k.get("sd") is not None else None
    return nd


# =====================================================================
#                          scale reference
# =====================================================================
def reference_state(folder):
    """'new' (no such folder or empty), 'reference' (holds a reference) or 'other' (holds something else)."""
    if not os.path.isdir(folder) or not os.listdir(folder):
        return "new"
    return "reference" if os.path.isfile(os.path.join(folder, REF_FILE)) else "other"


def load_reference(folder, features=False):
    """reference.json of a scale reference (ValueError when the folder is not one); with `features` also
    the features and the coarse mask."""
    import numpy as np
    path = os.path.join(folder, REF_FILE)
    if not os.path.isfile(path):
        raise ValueError("no %s in the folder" % REF_FILE)
    with open(path, encoding="utf-8") as f:
        ref = json.load(f)
    if ref.get("app") != "seals-scale-reference" or not ref.get("k"):
        raise ValueError("%s is not a scale reference" % REF_FILE)
    if features:
        import cv2
        z = np.load(os.path.join(folder, "features.npz"))
        ref["feats"] = [(z["xy%d" % c], z["des%d" % c]) for c in range(3)]
        ref["mask"] = cv2.imdecode(np.fromfile(os.path.join(folder, "mask.png"), dtype=np.uint8),
                                   cv2.IMREAD_GRAYSCALE)
    return ref


def describe_reference(ref):
    k = "k = %.3f" % ref["k"]
    if ref.get("k_source") == "rods":
        k += " by %d rods" % ref.get("k_n", 0)
        if ref.get("k_sd") is not None:
            from pvpl import scale as S
            sp = S.rods_spread(ref["k"], ref["k_sd"])
            k += (" (they agree within %.1f%%)" % sp if sp <= S.MAX_ROD_SPREAD else
                  " - not a good reference, they differ by %.1f%% (limit %g%%)" % (sp, S.MAX_ROD_SPREAD))
    elif ref.get("k_source") == "transfer":
        k += ", transferred from another flight"
    else:
        k += ", entered by hand"
    return "%s%s\n%s; picture %.1f cm/px; %s" % (
        ref.get("title", "?"), " (%s)" % ref["date"] if ref.get("date") else "", k, ref["res"] * 100,
        "relief from the %s" % ref["surface"] if ref.get("surface") else "no relief")


def save_reference(chunk, folder, k, res, step, log=print, project=None):
    """Save the chunk as a scale reference in `folder` (new, empty, or an older reference that is replaced).
    k: {"k", "source": "rods" | "entered" | "transfer", "n", "sd", "rods"}. Returns reference.json as a dict."""
    import cv2
    import numpy as np
    state = reference_state(folder)
    if state == "other":
        raise RuntimeError("The folder holds other files. Choose an empty folder for the reference.")
    crs = export_crs(chunk)
    res = plan_resolution(chunk, crs, res)[0]
    work = folder.rstrip("\\/") + ".part"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        side = prepare(chunk, crs, res, os.path.join(work, "tiles"), step, log)
        with open(os.path.join(work, "features.npz"), "wb") as f:
            np.savez(f, **{"%s%d" % (n, c): side["feats"][c][i] for c in range(3) for i, n in enumerate(("xy", "des"))})
        ok, buf = cv2.imencode(".png", side["mask"])
        buf.tofile(os.path.join(work, "mask.png"))
        rods = k.get("rods") or []
        px = lambda p: [round((p[0] - side["x0"]) / side["res"], 1), round((side["y1"] - p[1]) / side["res"], 1)]
        ref = {"app": "seals-scale-reference", "format": 1, "title": chunk_title(chunk, project),
               "date": flight_date(chunk), "created": datetime.datetime.now().isoformat(timespec="seconds"),
               "k": round(float(k["k"]), 5), "k_source": k.get("source", "entered"), "k_n": k.get("n"),
               "k_sd": k.get("sd"), "k_from": k.get("from"),
               "rods": [{n: rd[n] for n in ("label", "true_m", "measured_m")} for rd in rods],
               # where the rods lie on the picture (pixels): k of the reference is known there
               "rodpx": [px(rd["ends"][0]) + px(rd["ends"][1]) for rd in rods if rd.get("ends")],
               "features": [int(len(f[0])) for f in side["feats"]]}
        ref.update({n: side[n] for n in ("W", "H", "res", "x0", "y1", "crs", "o", "r", "mask_cell", "surface",
                                         "dem_cell", "sealpts")})
        with open(os.path.join(work, REF_FILE), "w", encoding="utf-8") as f:
            json.dump(ref, f, ensure_ascii=False, indent=1)
        os.makedirs(folder, exist_ok=True)
        for name in REF_ITEMS:                       # an older reference in the folder is replaced
            p = os.path.join(folder, name)
            if os.path.isdir(p):
                shutil.rmtree(p)
            elif os.path.exists(p):
                os.remove(p)
        for name in REF_ITEMS:
            shutil.move(os.path.join(work, name), os.path.join(folder, name))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if meta_set(chunk, META_K, "%.5f" % ref["k"]):
        meta_set(chunk, META_INFO, json.dumps({"source": ref["k_source"], "n": ref["k_n"], "sd": ref["k_sd"],
                                               "date": ref["created"][:10]}))
    return ref


# =====================================================================
#                 check of a flight against the reference
# =====================================================================
def run_check(chunk, ref_dir, step, log=print, folder=None, project=None):
    """Picture and control points of the active flight against a scale reference; writes the folder of
    the check (page tiles, session.json). Returns the folder."""
    import numpy as np
    from pvpl import scale as S
    t0 = time.time()
    ref = load_reference(ref_dir, features=True)
    own = export_crs(chunk)
    on_map = bool(ref.get("crs")) and own is not None       # both are in map coordinates: same projection
    crs = ref["crs"] if on_map else own
    res = plan_resolution(chunk, crs, ref["res"])[0]
    made = folder is None
    if made:
        folder = results_dir("scale", datetime.datetime.now())
    try:
        side = prepare(chunk, crs, res, os.path.join(folder, "tiles", "cur"),
                       lambda f, t: step(0.85 * f, t), log)
        step(0.86, "Searching the same rocks on both orthomosaics")
        m = S.match(ref["feats"], side["feats"], geo=on_map, step=lambda f: step(0.86 + 0.11 * f, None))
        step(0.97, "Writing the check page")
        shutil.copytree(os.path.join(ref_dir, "tiles"), os.path.join(folder, "tiles", "ref"))
        # placing by the map coordinates alone: the same place, metres from the corner of each picture
        T0 = [1.0, 0.0, ref["x0"] - side["x0"], side["y1"] - ref["y1"]] if on_map else [1.0, 0.0, 0.0, 0.0]
        pair = {"id": "ref|cur", "a": "ref", "b": "cur", "auto": None, "src": "geo", "T0": T0, "pts": []}
        plain = lambda d: {k: v for k, v in d.items() if k not in ("P", "Q", "kind", "parts")}
        auto = plain(m)
        if "error" not in m:
            # metres from the corner of each picture; the first group is the largest part of the site
            G = [(np.c_[g["P"][:, 0] - ref["x0"], ref["y1"] - g["P"][:, 1]],
                  np.c_[g["Q"][:, 0] - side["x0"], side["y1"] - g["Q"][:, 1]], g["kind"])
                 for g in [m] + list(m.get("parts") or [])]
            rods = np.asarray(ref.get("rodpx") or [], np.float64).reshape(-1, 4)
            on_part = S.rods_per_part([g[0] for g in G], (rods[:, :2] + rods[:, 2:]) / 2.0 * ref["res"], ROD_NEAR)
            main = S.part_with_rods(on_part)         # the scale goes through the part where the rods lay
            Pm, Qm, kind = G[main]
            f = S.fit(Pm, Qm)
            pa, pb = Pm / ref["res"], Qm / side["res"]
            ch = S.pick(Pm, kind, N_FIRST)
            pair.update(src="auto", T0=[round(v, 6) for v in f["a"] + f["t"]],
                        auto={"scale": round(f["scale"], 5), "n": int(f["n"]), "tex": int((kind == 0).sum()),
                              "rms": round(f["rms"] * 100, 1), "rot": round(f["turn_deg"], 2)},
                        pts=[[round(float(pa[i, 0]), 2), round(float(pa[i, 1]), 2), round(float(pb[i, 0]), 2),
                              round(float(pb[i, 1]), 2), int(kind[i])] for i in ch])
            auto["scale_all"] = f["scale"]
            auto["parts"] = [plain(p) for p in m.get("parts") or []]
            if len(rods):
                pair["rods"] = {"all": int(len(rods)), "near": int(sum(on_part)), "here": int(on_part[main]),
                                "chosen": bool(main != 0), "r": ROD_NEAR}
            az = complex(*f["a"])
            parts = []
            for i, (P2, Q2, k2) in enumerate(G):     # the other parts: how each lies against the chosen one
                if i == main:
                    continue
                f2 = S.fit(P2, Q2)
                z = P2[:, 0] + 1j * P2[:, 1]
                apart = float(np.median(abs(az * z + complex(*f["t"]) - complex(*f2["a"]) * z - complex(*f2["t"]))))
                show = S.pick(P2, k2, 60)
                parts.append({"n": int(f2["n"]), "scale": round(f2["scale"], 5),
                              "turn": round(f2["turn_deg"] - f["turn_deg"], 2), "apart": round(apart, 2),
                              "rods": int(on_part[i]),
                              "pts": [[round(float(P2[j, 0] / ref["res"]), 1), round(float(P2[j, 1] / ref["res"]), 1),
                                       round(float(Q2[j, 0] / side["res"]), 1),
                                       round(float(Q2[j, 1] / side["res"]), 1)] for j in show]})
            if parts:
                pair["parts"] = parts
        else:
            ov, gap = S.overlap_gap(ref["mask"], ref["mask_cell"], side["mask"], side["mask_cell"], T0)
            pair.update(overlap=round(ov, 3), gap=round(gap, 1))
            log("Seals Scale: no control points found automatically (%s)" % m["error"])
        kref = {"k": ref["k"], "source": ref.get("k_source"), "n": ref.get("k_n"), "sd": ref.get("k_sd")}
        title = chunk_title(chunk, project)
        ses = {"app": "seals-scale-check", "format": 1,
               "created": datetime.datetime.now().isoformat(timespec="seconds"),
               "project": Metashape.app.document.path if project is None else project,
               "chunk": chunk.label, "chunk_key": getattr(chunk, "key", None), "title": title,
               "date": flight_date(chunk), "reference_dir": ref_dir, "reference": ref.get("title"),
               "reference_date": ref.get("date"), "k_ref": kref, "auto": auto,
               "seconds": round(time.time() - t0, 1),
               "nodes": {"ref": _page_node("ref", ref, ref.get("title", "reference"), ref.get("date") or "", kref),
                         "cur": _page_node("cur", side, title, flight_date(chunk))},
               "pairs": [pair]}
        with open(os.path.join(folder, SESSION_FILE), "w", encoding="utf-8") as f:
            json.dump(ses, f, ensure_ascii=False, indent=1)
        step(1.0, None)
    except BaseException:
        if made:
            shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def site_notes(pair):
    """What the search found about the site besides the scale, in plain words: the parts that lie differently
    on the two orthomosaics and where the rods of the reference flight lay. A list of sentences."""
    if not pair.get("auto"):
        return []
    out, worst = [], 0.0
    parts, rods = pair.get("parts") or [], pair.get("rods") or {}
    for pt in parts:
        d = (pt["scale"] / pair["auto"]["scale"] - 1.0) * 100
        worst = max(worst, abs(d))
        s = ("Another part of the site (%d points found, violet dots on the page) lies differently on the two "
             "orthomosaics: it is %s against the part with the control points. Its own scale is %.4f: %s."
             % (pt["n"], "turned by %.1f deg" % abs(pt["turn"]) if abs(pt["turn"]) >= 0.3
                else "shifted by %.1f m" % pt["apart"], pt["scale"],
                "less than 0.1% apart" if abs(d) < 0.1 else "%.1f%% %s" % (abs(d), "more" if d > 0 else "less")))
        if pt.get("rods"):
            s += " Rods of the reference flight on it: %d." % pt["rods"]
        out.append(s)
    if parts:
        out.append("The control points are on the part where rods of the reference flight lay."
                   if rods.get("chosen") else "The control points are on the largest part.")
    if worst >= 0.3:
        out.append("k of this flight holds for the part with the control points; on the other part lengths may "
                   "differ from it by up to %.1f%%." % worst)
    if rods.get("all"):
        s = ("Rods of the reference flight within %d m of the control points found: %d of %d."
             % (ROD_NEAR, rods["near"], rods["all"]))
        if 2 * rods["near"] < rods["all"]:
            s += (" k of the reference flight was measured where its rods lay (white lines on the page); the "
                  "check takes it as the same on the rocks with the control points.")
        out.append(s)
    return out


def load_session(folder):
    path = os.path.join(folder, SESSION_FILE)
    if not os.path.isfile(path):
        raise ValueError("no %s in the folder" % SESSION_FILE)
    with open(path, encoding="utf-8") as f:
        ses = json.load(f)
    if ses.get("app") != "seals-scale-check":
        raise ValueError("%s is not a scale check" % SESSION_FILE)
    return ses


def _saved_state(folder):
    """State of the points kept by an earlier 'Save result' on the page, in the form the page reads."""
    try:
        with open(os.path.join(folder, RESULT_FILE), encoding="utf-8") as f:
            res = json.load(f)
        out = {}
        for p in res["pairs"]:
            out[p["id"]] = {"status": p.get("status") or "", "note": p.get("note") or "",
                            "pts": [{"id": q["id"], "a": q["a"], "b": q["b"],
                                     "st": q["st"] if q.get("st") in ("ok", "del") else "new",
                                     "src": q.get("src") or "auto", "kind": q.get("kind"),
                                     "moved": bool(q.get("moved"))} for q in p.get("pts", [])]}
        return out
    except Exception:
        return None


def write_page(folder, token, lang="en", show_help=True):
    """index.html, app.js and data.js of the check in its folder. Opened from the folder itself (double
    click on index.html) the page works too: 'Save result' then gives a file instead of sending it here."""
    from pvpl import scale as S
    ses = load_session(folder)
    for name in ("index.html", "app.js"):
        shutil.copyfile(os.path.join(PAGE_DIR, name), os.path.join(folder, name))
    data = {"version": "check-" + re.sub(r"\D", "", ses["created"]), "lang": lang, "tile": S.TILE,
            "name": ses["title"], "help": bool(show_help), "save_url": "save?t=" + token,
            "nodes": ses["nodes"], "pairs": ses["pairs"]}
    state = _saved_state(folder)
    if state:
        data["state"] = state
    S.write_data_js(os.path.join(folder, "data.js"), data)


def _python_exe():
    """python.exe of Metashape's own Python (the page server runs in it as a separate process)."""
    cands = [os.path.join(sys.prefix, "python.exe"), os.path.join(sys.prefix, "bin", "python3"),
             os.path.join(os.path.dirname(sys.executable), "python", "python.exe")]
    if os.path.basename(sys.executable).lower().startswith("python"):
        cands.insert(0, sys.executable)
    for p in cands:
        if os.path.isfile(p):
            return p
    return None


class PageServer(object):
    """The page server of one check folder: a separate process, or a thread of this program when a
    process cannot be started (a thread works while a window of the plugin is open)."""

    def __init__(self, folder):
        self.folder, self.token = folder, secrets.token_urlsafe(18)
        self.proc = self.httpd = self.port = None

    @property
    def url(self):
        return "http://127.0.0.1:%d/" % self.port

    def start(self, log=print):
        info = os.path.join(self.folder, "server.json")
        if os.path.exists(info):
            os.remove(info)
        py = _python_exe()
        if py is not None:
            try:
                self.proc = subprocess.Popen(
                    [py, "-I", "-B", os.path.join(HERE, "scale_server.py"), "--dir", self.folder, "--token",
                     self.token, "--parent", str(os.getpid())],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                t0 = time.time()
                while time.time() - t0 < 15 and self.proc.poll() is None:
                    if os.path.exists(info):
                        with open(info, encoding="utf-8") as f:
                            self.port = int(json.load(f)["port"])
                        break
                    time.sleep(0.05)
            except Exception as e:
                log("Seals Scale: page server process not started (%s)" % e)
            if self.port is None:
                self.stop()
        if self.port is None:
            from metashape_plugin import scale_server
            self.httpd, self.port = scale_server.serve_in_thread(self.folder, self.token)
        return self.url

    def stop(self):
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(5)
            except Exception:
                pass
            self.proc = None
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
        self.port = None


# =====================================================================
#                               result
# =====================================================================
def read_result(folder):
    """Numbers of the check from what the page saved. None when the page has saved nothing yet."""
    from pvpl import scale as S
    path = os.path.join(folder, RESULT_FILE)
    if not os.path.isfile(path):
        return None
    ses = load_session(folder)
    with open(path, encoding="utf-8") as f:
        res = json.load(f)
    pair = ses["pairs"][0]
    got = next((p for p in res.get("pairs", []) if p.get("id") == pair["id"]), None)
    if got is None:
        return None
    A, B = ses["nodes"][pair["a"]], ses["nodes"][pair["b"]]
    pts = got.get("pts", [])
    ok = [q for q in pts if q.get("st") == "ok"]
    out = {"title": ses["title"], "date": ses.get("date"), "reference": ses.get("reference"),
           "reference_date": ses.get("reference_date"), "saved": res.get("saved"),
           "status": got.get("status") or "", "note": got.get("note") or "", "n_points": len(pts),
           "n_checked": len(ok), "n_removed": sum(1 for q in pts if q.get("st") == "del"),
           "n_moved": sum(1 for q in ok if q.get("moved")), "k_ref": ses["k_ref"]["k"],
           "k_ref_source": ses["k_ref"].get("source"), "k_ref_n": ses["k_ref"].get("n"),
           "auto_scale": pair["auto"]["scale"] if pair.get("auto") else None,
           "auto_n": pair["auto"]["n"] if pair.get("auto") else 0, "notes": site_notes(pair),
           "scale": None, "scale_se": None, "rms_cm": None, "turn_deg": None, "k": None, "points": [],
           "ref_spread": S.rods_spread(ses["k_ref"]["k"], ses["k_ref"].get("sd")), "judge": None}
    f = S.fit([[q["a"][0] * A["res"], q["a"][1] * A["res"]] for q in ok],
              [[q["b"][0] * B["res"], q["b"][1] * B["res"]] for q in ok]) if len(ok) >= 3 else None
    mis = {}
    if f is not None:
        mis = {q["id"]: float(f["misfit"][i]) * 100 for i, q in enumerate(ok)}
        out.update(scale=f["scale"], scale_se=f["se"], rms_cm=f["rms"] * 100, turn_deg=f["turn_deg"],
                   k=ses["k_ref"]["k"] * f["scale"])
        out["judge"] = S.judge(out["k"], out["ref_spread"], 100.0 * f["se"] / f["scale"] if f["se"] is not None else None)
    for q in pts:
        out["points"].append({"id": q["id"], "ref_x_px": q["a"][0], "ref_y_px": q["a"][1],
                              "x_px": q["b"][0], "y_px": q["b"][1],
                              "state": {"ok": "checked", "del": "removed"}.get(q.get("st"), "not checked"),
                              "found_by": {"user": "hand", "pred": "computed"}.get(
                                  q.get("src"), "picture" if q.get("kind") == 0 else "relief"),
                              "moved": int(bool(q.get("moved"))),
                              "misfit_cm": round(mis[q["id"]], 2) if q["id"] in mis else ""})
    return out


def verdict_text(r):
    """Can the sizes of the checked flight be used?"""
    from pvpl import scale as S
    j = r.get("judge")
    if not j:
        return ""
    if j["why"] == "rods":
        return ("This check does not decide: the rods of the reference differ by %.1f%% (limit %g%%), and their error would "
                "pass to this flight. Lay the rods again, or judge the scale by the Metashape report." % (r["ref_spread"], S.MAX_ROD_SPREAD))
    if j["why"] == "points":
        return ("This check does not decide yet: the scale is known to +-%.1f%% only (limit %g%%). Check more points spread "
                "over the whole site." % (100.0 * r["scale_se"] / r["scale"], S.MAX_SE))
    return "Scale error %.1f%% (limit %g%%): %s." % (abs(j["error"]), S.MAX_ERROR, "the sizes of this flight can be used" if j["ok"]
                                                   else "use this flight for the count, not for sizes")


def result_text(r, notes=True):
    """The result in plain words (window and summary.txt). notes: with what the search found about the site
    (parts that lie differently, where the rods lay)."""
    if r["status"] == "none":
        return "Marked on the page: the two flights have no common ground. No scale."
    if r["scale"] is None:
        return ("Checked points: %d. At least 3 checked points are needed for the scale: press Enter on the "
                "points that are right, then \"Save result\" again." % r["n_checked"])
    kref = "%.3f" % r["k_ref"]
    if r.get("k_ref_source") == "rods" and r.get("k_ref_n"):
        kref += " (%d rods)" % r["k_ref_n"]
    d = (r["k"] - 1.0) * 100
    verdict = ("lengths on this orthomosaic are true" if abs(d) < 0.05 else
               "lengths on this orthomosaic are %.1f%% too %s" % (abs(d), "long" if d > 0 else "short"))
    lines = ["Checked points: %d (moved %d, removed %d)." % (r["n_checked"], r["n_moved"], r["n_removed"]),
             "Scale of this orthomosaic to the reference: %.4f%s (misfit of the points %.1f cm, turn %.2f deg)."
             % (r["scale"], " +- %.4f" % r["scale_se"] if r["scale_se"] is not None else "", r["rms_cm"],
                r["turn_deg"])]
    if r["auto_scale"]:
        lines.append("Automatic estimate by all %d points found: %.4f." % (r["auto_n"], r["auto_scale"]))
    lines += ["k of the reference flight: %s." % kref,
              "k of this flight = %.3f x %.4f = %.3f: %s." % (r["k_ref"], r["scale"], r["k"], verdict)]
    if verdict_text(r):
        lines.append(verdict_text(r))
    if r["n_checked"] < 6:
        lines.append("Few points: 6-12 checked points spread over the whole site give a steadier scale.")
    return "\n".join(lines + ((r.get("notes") or []) if notes else []))


def write_result(folder, r):
    """scale.csv (one line), points.csv, summary.txt in the folder of the check."""
    cols = ["flight", "date", "reference", "reference_date", "n_checked", "n_moved", "n_removed", "scale",
            "scale_se", "rms_cm", "turn_deg", "k_ref", "k", "error_percent", "sizes", "auto_scale", "auto_n", "status",
            "note", "saved"]
    j = r.get("judge") or {}
    row = dict(r, flight=r["title"], error_percent="%.2f" % j["error"] if j else "",
               sizes={True: "yes", False: "no"}.get(j["ok"], "undecided") if j else "")
    for c in ("scale", "scale_se", "auto_scale"):
        row[c] = "" if row[c] is None else "%.6f" % row[c]
    for c in ("rms_cm", "turn_deg"):
        row[c] = "" if row[c] is None else "%.3f" % row[c]
    row["k"] = "" if row["k"] is None else "%.5f" % row["k"]
    with open(os.path.join(folder, "scale.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerow(row)
    with open(os.path.join(folder, "points.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, ["id", "ref_x_px", "ref_y_px", "x_px", "y_px", "state", "found_by", "moved",
                               "misfit_cm"])
        w.writeheader()
        w.writerows(r["points"])
    write_text(os.path.join(folder, "summary.txt"),
               "Scale transfer\nFlight: %s%s\nReference: %s%s\n\n%s\n\nk = length on the orthomosaic / true "
               "length. Sizes in the tables of the 2D and 3D plugins are not changed by this check."
               % (r["title"], " (%s)" % r["date"] if r.get("date") else "", r["reference"],
                  " (%s)" % r["reference_date"] if r.get("reference_date") else "", result_text(r)))


def store_in_chunk(folder, r):
    """k of the flight into the chunk that was checked (when it is the active one). True when stored."""
    if r["k"] is None:
        return False
    ses = load_session(folder)
    doc = Metashape.app.document
    chunk = doc.chunk
    same = lambda p: os.path.normcase(os.path.normpath(p or ""))
    if chunk is None or same(doc.path) != same(ses.get("project")) or chunk.label != ses.get("chunk"):
        return False
    if not meta_set(chunk, META_K, "%.5f" % r["k"]):
        return False
    meta_set(chunk, META_INFO, json.dumps({"source": "transfer", "from": r["reference"], "scale": round(r["scale"], 6),
                                           "se": r["scale_se"], "n": r["n_checked"], "ref_spread": r.get("ref_spread"),
                                           "date": datetime.date.today().isoformat()}))
    return True


# =====================================================================
#                               windows
# =====================================================================
def _page_lang(o):
    if o.get("page_lang") in ("en", "ru"):
        return o["page_lang"]
    QtCore, _ = _qt()
    return "ru" if QtCore.QLocale.system().name().lower().startswith("ru") else "en"


def _open_url(url):
    import webbrowser
    try:
        if webbrowser.open(url):
            return True
    except Exception:
        pass
    try:
        QtCore, _ = _qt()
        try:
            from PySide2 import QtGui
        except ImportError:
            from PySide6 import QtGui
        return bool(QtGui.QDesktopServices.openUrl(QtCore.QUrl(url)))
    except Exception:
        return False


def session_dialog(folder, parent=None):
    """Window that stays open while the control points are checked in the browser: starts the page server,
    opens the page, shows the result as soon as the page saves it."""
    QtCore, QtWidgets = _qt()
    title = "Seals Scale"
    o = load_opts(APP, UI_DEFAULTS)
    ses = load_session(folder)
    srv = PageServer(folder)
    write_page(folder, srv.token, _page_lang(o), show_help=o["page_opened"] < 2)
    url = srv.start()
    save_opts(APP, {"page_opened": o["page_opened"] + 1})
    opened = _open_url(url)

    dlg = QtWidgets.QDialog(parent or main_window())
    dlg.setWindowTitle("Seals Scale: control points")
    dlg.setMinimumWidth(640)
    lay = QtWidgets.QVBoxLayout(dlg)
    pair = ses["pairs"][0]
    n_auto = pair["auto"]["n"] if pair.get("auto") else 0
    found = ("%d control points found automatically; the first %d are shown for checking."
             % (n_auto, len(pair["pts"])) if n_auto else
             "No control points were found automatically: find the same rocks on both pictures and add points "
             "(Ctrl+click).")
    for s in site_notes(pair):
        found += "<br>" + s
    head = QtWidgets.QLabel(
        "<b>%s</b> against the reference <b>%s</b><br>%s<br><br>The page with the control points %s:<br>"
        "<a href=\"%s\">%s</a><br><br>On the page: <b>Enter</b> - the point is right, drag a cross - move it, "
        "<b>Del</b> - remove it, <b>R</b> - relief. 6-12 checked points spread over the site are enough. "
        "Then press <b>Save result</b> on the page: the result appears here.<br>Keep this window open while "
        "you work on the page."
        % (ses["title"], ses.get("reference") or "?", found,
           "is open in your browser" if opened else "did not open by itself; open this address in a browser",
           url, url))
    head.setTextFormat(QtCore.Qt.RichText)
    head.setWordWrap(True)
    head.setOpenExternalLinks(True)
    head.setTextInteractionFlags(QtCore.Qt.TextBrowserInteraction)
    lay.addWidget(head)
    box = QtWidgets.QGroupBox("Result")
    bl = QtWidgets.QVBoxLayout(box)
    lb = QtWidgets.QLabel("Waiting for \"Save result\" on the page...")
    lb.setWordWrap(True)
    lb.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    lb.setMinimumHeight(lb.fontMetrics().lineSpacing() * 7)
    lb.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
    bl.addWidget(lb)
    lay.addWidget(box)
    row = QtWidgets.QHBoxLayout()
    bt_page = QtWidgets.QPushButton("Open the page")
    bt_dir = QtWidgets.QPushButton("Open results folder")
    bt_close = QtWidgets.QPushButton("Close")
    row.addWidget(bt_page); row.addWidget(bt_dir); row.addStretch(1); row.addWidget(bt_close)
    lay.addLayout(row)
    seen = {"mtime": None, "result": None}
    path = os.path.join(folder, RESULT_FILE)

    def fit_height():                       # a window does not grow by itself for a text that wraps
        h = lay.heightForWidth(dlg.width()) if lay.hasHeightForWidth() else 0
        if h > dlg.height():
            dlg.resize(dlg.width(), h)

    def show(r, fresh):
        text = result_text(r, notes=False)  # the notes about the site are above, in the head of the window
        if r["k"] is not None:
            try:
                write_result(folder, r)
                text += "\n\nSaved: scale.csv, points.csv, summary.txt in the results folder"
                if store_in_chunk(folder, r):
                    text += "; k is stored in the chunk (save the project to keep it)."
                else:
                    text += "."
            except Exception as e:
                text += "\n\nFiles not written: %s" % e
        lb.setText(("" if fresh else "Result saved earlier:\n") + text)
        fit_height()
        seen["result"] = r

    def poll():
        try:
            mt = os.path.getmtime(path) if os.path.isfile(path) else None
            if mt is None or mt == seen["mtime"]:
                return
            first = seen["mtime"] is None and not timer.isActive()
            seen["mtime"] = mt
            r = read_result(folder)
            if r is not None:
                show(r, not first)
        except Exception as e:
            lb.setText("Result not read: %s" % e)

    timer = QtCore.QTimer(dlg)
    timer.setInterval(700)
    timer.timeout.connect(poll)
    dlg.adjustSize()
    fit_height()
    poll()                                  # a result saved in an earlier sitting
    timer.start()
    bt_page.clicked.connect(lambda: _open_url(url))
    bt_dir.clicked.connect(lambda: open_folder(folder))
    bt_close.clicked.connect(dlg.accept)
    try:
        exec_dialog(dlg)
    finally:
        timer.stop()
        srv.stop()
    r = seen["result"]
    if r is not None and r["k"] is not None:
        print("Seals Scale: %s\n%s\nFolder: %s" % (ses["title"], result_text(r), folder))
    return r


def _default_reference_dir(chunk):
    doc = Metashape.app.document
    root = (os.path.splitext(doc.path)[0] + "_seals") if doc.path else os.path.join(os.path.expanduser("~"),
                                                                                    "Seals_results")
    name = "scale_reference"
    if len(doc.chunks) > 1 and chunk.label:
        name += "_" + re.sub(r"[^\w\-]+", "_", chunk.label).strip("_")
    return os.path.join(root, name)


def _run_with_progress(parent, title, work):
    """Run work(step) under the progress window. Returns its value, or None after an error or Stop."""
    _, QtWidgets = _qt()
    prog = make_progress(parent, title)
    prog.show()
    QtWidgets.QApplication.processEvents()
    t0 = time.time()
    state = {"text": "Starting..."}

    def step(frac, text):
        if text:
            state["text"] = text
        prog.setValue(int(max(0.0, min(1.0, frac)) * 1000))
        prog.setLabelText("%s\nElapsed %d s." % (state["text"], time.time() - t0))
        QtWidgets.QApplication.processEvents()
        if prog.wasCanceled():
            raise Cancelled()

    result = err = None
    try:
        result = work(step)
    except Cancelled:
        err = "Stopped."
    except Exception as e:
        import traceback
        traceback.print_exc()
        err = "Error: %s" % e
    prog.finish()
    if err:
        message(title, err, warning=True)
    return result


def show_dialog():
    QtCore, QtWidgets = _qt()
    title = "Seals Scale"
    if not check_deps(title):
        return
    parent = main_window()
    doc = Metashape.app.document
    chunk = doc.chunk
    if chunk is None or chunk.orthomosaic is None:
        message(title, "The active chunk has no orthomosaic.\n\nThe scale is checked on the orthomosaic: build it "
                       "first (\"Seals/0: Build 3D model for seal measurements\").", warning=True)
        return
    o = load_opts(APP, UI_DEFAULTS)
    crs = export_crs(chunk)
    layers = line_layers(chunk)
    kept = stored_scale(chunk)
    action = {"do": None}

    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("Seals Scale: transfer scale from a flight with rods")
    dlg.setMinimumWidth(660)
    top = QtWidgets.QVBoxLayout(dlg)
    intro = QtWidgets.QLabel(
        "k = length on the orthomosaic / true length. A flight with rods of known length gives k; it is saved "
        "once as the scale reference of the site. Every other flight of the site gets its k through the same "
        "rocks found on both orthomosaics: you check them on a page in the browser.")
    intro.setWordWrap(True)
    top.addWidget(intro)
    g_chunk = QtWidgets.QGroupBox("This chunk")
    v_chunk = QtWidgets.QVBoxLayout(g_chunk)
    try:
        native = plan_resolution(chunk, crs, 0.0)[0]
    except Exception:
        native = 0.0
    txt = "%s: orthomosaic %.2f cm/px; %s." % (chunk_title(chunk), native * 100, surface_note(chunk)[1])
    if crs is None:
        txt += "\nThe orthomosaic has no map coordinates: its own units are taken as metres."
    if kept is not None:
        txt += "\nk stored in the chunk: %.3f (%s%s)." % (
            kept["k"], {"rods": "by rods", "transfer": "transferred from %s" % kept.get("from", "a reference"),
                        "entered": "entered by hand"}.get(kept.get("source"), "earlier run"),
            ", %s" % kept["date"] if kept.get("date") else "")
    lb_chunk = QtWidgets.QLabel(txt)
    lb_chunk.setWordWrap(True)
    v_chunk.addWidget(lb_chunk)
    top.addWidget(g_chunk)

    rb_check = QtWidgets.QRadioButton("Check this flight against a scale reference")
    rb_ref = QtWidgets.QRadioButton("This is the flight with rods: save it as the scale reference of the site")
    (rb_ref if o["mode"] == "reference" else rb_check).setChecked(True)

    g_check = QtWidgets.QWidget()
    f_check = QtWidgets.QFormLayout(g_check)
    f_check.setContentsMargins(22, 0, 0, 6)
    ed_ref = QtWidgets.QLineEdit(o["ref_dir"])
    bt_ref = QtWidgets.QPushButton("…")
    r1 = QtWidgets.QHBoxLayout(); r1.addWidget(ed_ref); r1.addWidget(bt_ref)
    f_check.addRow("Reference folder:", r1)
    lb_ref = QtWidgets.QLabel()
    lb_ref.setWordWrap(True)
    lb_ref.setMinimumHeight(lb_ref.fontMetrics().lineSpacing() * 2 + 4)
    f_check.addRow(lb_ref)

    g_ref = QtWidgets.QWidget()
    f_ref = QtWidgets.QFormLayout(g_ref)
    f_ref.setContentsMargins(22, 0, 0, 6)
    cb_k = QtWidgets.QComboBox()
    sources = []
    try:
        pic_crs = export_crs(chunk)                  # the places of the rods are kept with the reference
    except Exception:
        pic_crs = None
    try:
        n_bars = len(rods_in_bars(chunk, 1.0))
    except Exception:
        n_bars = 0
    if n_bars:
        sources.append(("bars", None))
        cb_k.addItem("rods as scale bars between markers (%d)" % n_bars)
    for g, label, n in layers:
        sources.append(("lines", g))
        cb_k.addItem("rods drawn as lines: layer \"%s\" (%d)" % (label, n))
    sources.append(("entered", None))
    cb_k.addItem("entered by hand")
    if kept is not None and kept.get("source") == "transfer":
        sources.append(("transfer", None))
        cb_k.addItem("transferred to this chunk from another flight: %.3f" % kept["k"])
    # rods first: scale bars, else a layer named as rods; any other layer of lines only when chosen by hand
    first = 0 if n_bars else next((i for i, (g, label, n) in enumerate(layers) if rod_name(label)), len(layers))
    cb_k.setCurrentIndex(first)
    f_ref.addRow("k of this flight:", cb_k)
    sp_len = dspin(0.05, 50.0, 0.01, 3, o["rod_len_m"])
    sp_len.setToolTip("True length of the rods, m. A scale bar with a distance in the Reference pane and a line\n"
                      "whose name is a length (for example 0.96) have their own true length; this value is\n"
                      "used for the others.")
    f_ref.addRow("   true length of a rod, m:", sp_len)
    sp_k = dspin(0.2, 5.0, 0.001, 4, o["k_entered"])
    f_ref.addRow("   k:", sp_k)
    lb_k = QtWidgets.QLabel()
    lb_k.setWordWrap(True)
    lb_k.setMinimumHeight(lb_k.fontMetrics().lineSpacing() * 2 + 4)
    f_ref.addRow(lb_k)
    ed_save = QtWidgets.QLineEdit(_default_reference_dir(chunk))
    bt_save = QtWidgets.QPushButton("…")
    r2 = QtWidgets.QHBoxLayout(); r2.addWidget(ed_save); r2.addWidget(bt_save)
    f_ref.addRow("Save to folder:", r2)
    sp_res = dspin(0.5, 20.0, 0.5, 1, o["res_cm"])
    sp_res.setToolTip("Pixel size of the picture kept in the reference and shown on the page.\n"
                      "Flights checked against the reference are read at the same pixel size.")
    f_ref.addRow("Picture, cm/px:", sp_res)

    top.addWidget(rb_check); top.addWidget(g_check); top.addWidget(rb_ref); top.addWidget(g_ref)
    f_page = QtWidgets.QFormLayout()
    cb_lang = QtWidgets.QComboBox()
    cb_lang.addItems(["English", "Русский"])
    cb_lang.setCurrentIndex(1 if _page_lang(o) == "ru" else 0)
    f_page.addRow("Language of the check page:", cb_lang)
    top.addLayout(f_page)
    bottom = QtWidgets.QHBoxLayout()
    bt_reload = QtWidgets.QPushButton("Reload code")
    bt_reload.setToolTip("Re-read the plugin files after an update, without restarting Metashape")
    bt_old = QtWidgets.QPushButton("Open an earlier check...")
    bt_old.setToolTip("Open the page of a check made before (folder scale_... next to the project)")
    bt_run = QtWidgets.QPushButton("Run")
    bt_run.setDefault(True)
    bt_close = QtWidgets.QPushButton("Close")
    bottom.addWidget(bt_reload); bottom.addWidget(bt_old); bottom.addStretch(1)
    bottom.addWidget(bt_run); bottom.addWidget(bt_close)
    top.addLayout(bottom)
    kinfo = {"v": None}

    def refresh(*_):
        check = rb_check.isChecked()
        g_check.setEnabled(check)
        g_ref.setEnabled(not check)
        bt_run.setText("Find control points" if check else "Save reference")
        ok = True
        if check:
            try:
                lb_ref.setText(describe_reference(load_reference(ed_ref.text().strip())))
            except Exception as e:
                lb_ref.setText("No scale reference here (%s). Save one from the flight with rods first." % e
                               if ed_ref.text().strip() else "Choose the folder of the scale reference of this site.")
                ok = False
        else:
            kind, g = sources[cb_k.currentIndex()]
            sp_len.setEnabled(kind in ("bars", "lines"))
            sp_k.setEnabled(kind == "entered")
            kinfo["v"] = None
            if kind in ("bars", "lines"):
                try:
                    from pvpl import scale as S
                    rods = (rods_in_bars(chunk, sp_len.value(), pic_crs) if kind == "bars"
                            else rods_in_layer(chunk, g, sp_len.value(), pic_crs))
                    kk = S.rods_k([r["measured_m"] for r in rods], [r["true_m"] for r in rods])
                    kinfo["v"] = dict(kk, source="rods", rods=rods)
                    lens = sorted(set(r["true_m"] for r in rods))
                    sp = S.rods_spread(kk["k"], kk["sd"])
                    txt = ("%d rods (true length %s m): k = %.3f%s. Lengths on this orthomosaic are %s."
                           % (kk["n"], ", ".join("%g" % v for v in lens[:6]) + (", ..." if len(lens) > 6 else ""),
                              kk["k"], ", SD %.3f" % kk["sd"] if kk["sd"] is not None else "",
                              "true" if abs(kk["k"] - 1) < 0.0005 else
                              "%.1f%% too %s" % (abs(kk["k"] - 1) * 100, "long" if kk["k"] > 1 else "short")))
                    if not 0.7 <= kk["k"] <= 1.4 or (kk["sd"] or 0) > 0.15:
                        txt += (" These do not look like rods of this length: check what is chosen and the "
                                "true length.")
                    elif sp is not None:
                        txt += (" The rods agree within %.1f%%: a good reference." % sp if sp <= S.MAX_ROD_SPREAD else
                                " The rods differ by %.1f%% (limit %g%%): not a good reference, their error would pass to every "
                                "flight checked against it." % (sp, S.MAX_ROD_SPREAD))
                    lb_k.setText(txt)
                except Exception as e:
                    lb_k.setText("Rods not read: %s" % e)
                    ok = False
            elif kind == "entered":
                kinfo["v"] = {"k": sp_k.value(), "source": "entered", "n": None, "sd": None}
                lb_k.setText("To have k computed here, give the rods in the chunk: a scale bar between two markers "
                             "on the ends of each rod, or one line per rod on the orthomosaic (Draw Polyline). "
                             "Or enter k known from elsewhere.")
            else:
                kinfo["v"] = {"k": kept["k"], "source": "transfer", "n": kept.get("n"), "sd": None,
                              "from": kept.get("from")}
                lb_k.setText("k of this chunk came from the reference \"%s\": a chain of transfers adds up the "
                             "errors of its links." % kept.get("from", "?"))
        bt_run.setEnabled(ok)

    def browse(edit, caption):
        d = QtWidgets.QFileDialog.getExistingDirectory(dlg, caption, edit.text() or os.path.dirname(doc.path or ""))
        if d:
            edit.setText(os.path.normpath(d))
            refresh()

    def close_with(what):
        action["do"] = what
        dlg.accept()

    rb_check.toggled.connect(refresh)
    cb_k.currentIndexChanged.connect(refresh)
    sp_len.valueChanged.connect(refresh)
    sp_k.valueChanged.connect(refresh)
    ed_ref.editingFinished.connect(refresh)
    bt_ref.clicked.connect(lambda: browse(ed_ref, "Scale reference folder"))
    bt_save.clicked.connect(lambda: browse(ed_save, "Folder for the scale reference"))
    bt_reload.clicked.connect(lambda: close_with("reload"))
    bt_old.clicked.connect(lambda: close_with("old"))
    bt_run.clicked.connect(lambda: close_with("run"))
    bt_close.clicked.connect(dlg.reject)
    refresh()
    exec_dialog(dlg)
    if action["do"] is None:
        return
    lang = "ru" if cb_lang.currentIndex() == 1 else "en"
    o.update(mode="check" if rb_check.isChecked() else "reference", ref_dir=ed_ref.text().strip(),
             rod_len_m=sp_len.value(), k_entered=sp_k.value(), res_cm=sp_res.value(), page_lang=lang)
    save_opts(APP, {k: v for k, v in o.items() if k != "page_opened"})
    if action["do"] == "reload":
        reload_code()
        sys.modules[__name__].show_dialog()
        return
    if action["do"] == "old":
        start = (os.path.splitext(doc.path)[0] + "_seals") if doc.path else os.path.expanduser("~")
        d = QtWidgets.QFileDialog.getExistingDirectory(parent, "Folder of an earlier check (scale_...)",
                                                       start if os.path.isdir(start) else os.path.dirname(start))
        if d:
            try:
                load_session(d)
            except Exception as e:
                message(title, "This folder is not a scale check (%s)." % e, warning=True)
                return
            session_dialog(os.path.normpath(d), parent)
        return

    if o["mode"] == "reference":
        folder = os.path.normpath(ed_save.text().strip())
        k = kinfo["v"]
        if k is None or not (0.2 <= k["k"] <= 5.0):
            message(title, "k of this flight is not known: draw the rods as lines or enter k.", warning=True)
            return
        from pvpl import scale as S
        sp = S.rods_spread(k["k"], k.get("sd")) if k["source"] == "rods" else None
        if sp is not None and sp > S.MAX_ROD_SPREAD:
            ask = QtWidgets.QMessageBox.question(
                parent, title, "The rods of this flight differ by %.1f%% (limit %g%%). Checks against it will not decide whether the "
                "sizes of a flight can be used.\n\nSave it as the scale reference anyway?" % (sp, S.MAX_ROD_SPREAD),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
            if ask != QtWidgets.QMessageBox.Yes:
                return
        state = reference_state(folder)
        if state == "other":
            message(title, "The folder holds other files:\n%s\n\nChoose an empty folder for the reference." % folder,
                    warning=True)
            return
        if state == "reference":
            try:
                old = describe_reference(load_reference(folder))
            except Exception:
                old = "(not readable)"
            ask = QtWidgets.QMessageBox.question(parent, title, "The folder already holds a scale reference:\n\n%s"
                                                 "\n\nReplace it with this chunk?" % old)
            if ask != QtWidgets.QMessageBox.Yes:
                return
        ref = _run_with_progress(parent, title, lambda step: save_reference(chunk, folder, k, o["res_cm"] / 100.0, step))
        if ref is None:
            return
        save_opts(APP, {"ref_dir": folder})
        msg = ("Scale reference saved:\n%s\n\n%s\n\nFeatures: %d on the picture, %d on the relief.\n\nNext: open the "
               "project of another flight of this site and run \"Check this flight against a scale reference\" "
               "with this folder. The folder keeps the map position of the site, like the project itself."
               % (folder, describe_reference(ref), ref["features"][0], ref["features"][1] + ref["features"][2]))
        print(msg)
        show_results(title, msg, folder)
        return

    ref_dir = os.path.normpath(o["ref_dir"])
    folder = _run_with_progress(parent, title, lambda step: run_check(chunk, ref_dir, step))
    if folder is not None:
        session_dialog(folder, parent)
