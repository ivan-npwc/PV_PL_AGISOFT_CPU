# -*- coding: utf-8 -*-
"""
Seals Build - Agisoft Metashape Professional plugin: builds a project that is detailed enough
for 3D measurements of seals (and for 2D detection), with a resolution check before and after.

The open project is NEVER changed (it holds the counts and the annotation). Everything is built
in a separate model project next to it, <name>_Model.psx:
  * it does not exist yet -> it is created with the photos of the open chunk (or of a chosen folder);
  * it exists -> the plugin continues in it (only the missing steps run);
  * the open project is itself a model project (name with "_Model") -> it is used directly.
The photos are only read: if the open project points to moved photo files, they are looked up
elsewhere for the model project, the cameras of the open project stay as they are.

Steps (each can be skipped; what is already good enough is unticked automatically):
  1. add photos (only to an empty chunk of the model project)
  2. align photos: High accuracy, generic + reference preselection, high key/tie point limits,
     guided matching (the settings of the PV_PL R scripts that gave good seal models)
  3. clean tie points (reconstruction uncertainty, projection accuracy, reprojection error; never
     more than 30 / 20 / 10 % of the points) and optimize cameras: f, cx, cy, k1-k3, p1, p2
     (b1, b2 only on request: on nadir drone flights they are poorly determined)
  4. depth maps: Ultra quality, Mild filtering (keeps small objects like seals)
  5. mesh from the depth maps: arbitrary surface, vertex colours, face count chosen from the site
     area so that the edges are about L/70 (1.9 cm for a 1.3 m seal), capped (default 50 M faces)
  6. orthomosaic from that mesh at the photo resolution (or a given one)
The project is saved after every step, so a crash or Stop loses at most one step.

Before the depth maps the photo resolution is checked: if even Ultra depth maps cannot give enough
detail for seals, the plugin says so and asks before spending hours.

Menu: "Seals/0: Build 3D model for seal measurements..."
"""
import datetime
import json
import math
import os
import re
import sys
import time

from metashape_plugin.common import (Cancelled, Metashape, _call_kw, _enum, _qt, dspin, exec_dialog, load_opts,
                                     main_window, make_progress, message, reload_code, result_box,
                                     save_opts, show_results, write_text)
from metashape_plugin import resolution as RES

MENU = "Seals/0: Build 3D model for seal measurements..."
APP = "SealsBuild"
DEFAULTS = {
    "photos_recursive": False,     # add photos also from subfolders (DCIM/100MEDIA, 101MEDIA ...)
    "block_max": 1000,             # more photos -> depth maps, mesh, orthomosaic in blocks (0 = never)
    "block_overlap_m": 5.0,        # each block's model reaches this far beyond its core
    "align_downscale": 1,          # 0 Highest, 1 High, 2 Medium
    "keypoint_limit": 200000,
    "keypoint_limit_per_mpx": 5000,
    "tiepoint_limit": 50000,
    "guided_matching": True,
    "fit_b1b2": False,
    "dm_downscale": 1,             # 1 Ultra, 2 High, 4 Medium
    "dm_filter": "Mild",
    "max_neighbors": 16,
    "mesh_cm": 0.0,                # 0 = auto: seal length / MESH_PER_SEAL
    "max_faces_m": 50.0,
    "ortho_cm": 0.0,               # 0 = photo resolution
    "save_steps": True,
    "report": False,
}
MESH_PER_SEAL = 70                 # target: this many mesh edges along a typical seal
STEPS = ("photos", "align", "clean", "depth", "mesh", "ortho")
WEIGHTS = {"photos": 0.02, "align": 0.20, "clean": 0.05, "depth": 0.35, "mesh": 0.25, "ortho": 0.13}
NAMES = {"photos": "Add photos", "align": "Align photos", "clean": "Clean tie points, optimize cameras",
         "depth": "Depth maps", "mesh": "Mesh from depth maps", "ortho": "Orthomosaic from the mesh"}
ALIGN_Q = [("Highest", 0), ("High", 1), ("Medium", 2)]
DM_Q = [("Ultra", 1), ("High", 2), ("Medium", 4)]
DM_F = ["Mild", "Moderate", "Aggressive", "None"]
IMG_EXT = (".jpg", ".jpeg", ".tif", ".tiff", ".png", ".dng")
PHOTO_EXT = (".jpg", ".jpeg", ".tif", ".tiff", ".dng")     # .png folders are usually masks
FOLDER_HINTS = ("aerial", "water_mask", "dcim", "media", "image", "photo", "foto", "snimki", "raw")
SKIP_DIRS = (".files", "_seals", "__pycache__", ".git")
MIN_PHOTO_BYTES = 400000           # median file size below this: not survey photos (tiles, crops, masks)
# tie point cleaning: (criterion, threshold, max share of points removed)
CLEAN = (("ReconstructionUncertainty", 50.0, 0.30), ("ProjectionAccuracy", 10.0, 0.20),
         ("ReprojectionError", 1.0, 0.10))


# =====================================================================
#                          state of the chunk
# =====================================================================
def _aligned(chunk):
    cams = RES._regular_cameras(chunk)
    return sum(1 for c in cams if c.transform is not None), len(cams)


def _existing_dm_downscale(chunk):
    for a in (getattr(chunk, "depth_maps", None), getattr(chunk, "model", None)):
        if a is not None:
            ds = RES.build_info(a).get("dm_downscale")
            if ds:
                return ds
    return None


def site_area_m2(chunk):
    """Rough site area: the two largest sides of the chunk region (m2), or None."""
    s = RES.chunk_scale(chunk)
    try:
        sz = sorted([float(chunk.region.size[i]) for i in range(3)], reverse=True)
        return sz[0] * sz[1] * s * s if s else None
    except Exception:
        return None


def mesh_target_m(o, seal_len):
    return o["mesh_cm"] / 100.0 if o["mesh_cm"] > 0 else seal_len / MESH_PER_SEAL


def face_count(chunk, o, seal_len):
    """(faces, expected edge m, area m2): faces for the target edge over the site area, capped."""
    target = mesh_target_m(o, seal_len)
    area = site_area_m2(chunk)
    cap = int(o["max_faces_m"] * 1e6)
    if not area:
        return cap, None, None
    want = int(area / (0.433 * target * target))
    n = max(100000, min(cap, want))
    return n, (area / (0.433 * n)) ** 0.5, area


def plan(chunk, o, seal_len):
    """{step: (tick, status text)} - what to run by default."""
    n_al, n_cam = _aligned(chunk)
    p = {}
    p["photos"] = (n_cam == 0, "%d photos in the chunk" % n_cam if n_cam else "the chunk has no photos")
    need_align = n_cam == 0 or n_al < 0.9 * n_cam
    p["align"] = (need_align, "aligned %d of %d" % (n_al, n_cam) if n_cam else "")
    p["clean"] = (need_align, "")
    # mesh: redo if missing, not from depth maps, from coarser depth maps than chosen, or edges not good
    m = getattr(chunk, "model", None)
    need_mesh = need_align or m is None
    txt = "none"
    if m is not None:
        bi = RES.build_info(m)
        e = RES.mesh_edge_m(chunk, m)
        lv = RES.level(seal_len / e if e else None, RES.THR["mesh3d"])
        txt = "\"%s\": edges %s - %s" % (m.label or "model", "%.1f cm" % (e * 100) if e else "?", RES.WORDS[lv])
        # rebuilt only if it can get better with these settings (a "usable" mesh from Ultra depth
        # maps would come out the same - tick the step to rebuild it anyway, e.g. with more faces)
        if bi.get("model_source") not in (None, "depth maps") or (bi.get("dm_downscale") or 1) > o["dm_downscale"]:
            need_mesh = True
    ds = _existing_dm_downscale(chunk)
    has_dm = getattr(chunk, "depth_maps", None) is not None
    need_dm = need_align or (need_mesh and (not has_dm or (ds is not None and ds > o["dm_downscale"])))
    p["depth"] = (need_dm, ("exist: %s" % RES.DM_NAMES.get(ds, "x%s" % ds) if ds else "exist") if has_dm
                  else "none")
    p["mesh"] = (need_mesh, txt)
    o_ = getattr(chunk, "orthomosaic", None)
    need_o = need_mesh or o_ is None
    txt = "none"
    if o_ is not None:
        try:
            r = RES.raster_res_m(o_)
            lv = RES.level(seal_len / r, RES.THR["ortho2d"])
            txt = "%.2f cm/px - %s" % (r * 100, RES.WORDS[lv])
            need_o = need_o or lv == "insufficient"
        except Exception:
            txt = "exists"
    p["ortho"] = (need_o, txt)
    return p


# =====================================================================
#                  where are the photos (paths differ between projects)
# =====================================================================
def _skip_dir(name):
    n = name.lower()
    return n.startswith(".") or any(n.endswith(x) for x in SKIP_DIRS)


def list_images(folder, recursive=False):
    """Image files of a folder (sorted), optionally with its subfolders."""
    out = []
    if not folder or not os.path.isdir(folder):
        return out
    if recursive:
        for root, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not _skip_dir(d))
            out += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith(IMG_EXT)]
        return out
    for f in sorted(os.listdir(folder)):
        if f.lower().endswith(IMG_EXT) and os.path.isfile(os.path.join(folder, f)):
            out.append(os.path.join(folder, f))
    return out


def _photo_folder_info(d):
    """(n photos JPG/TIF/DNG, n PNG, median file size) of a folder, or None if it does not hold
    survey photos (fewer than 5 images, or small files: orthomosaic tiles, crops, masks)."""
    try:
        names = os.listdir(d)
    except Exception:
        return None, []
    imgs = [f for f in names if f.lower().endswith(IMG_EXT)]
    if len(imgs) < 5:
        return None, names
    sizes = []
    for f in imgs[:: max(1, len(imgs) // 5)][:5]:
        try:
            sizes.append(os.path.getsize(os.path.join(d, f)))
        except Exception:
            pass
    med = sorted(sizes)[len(sizes) // 2] if sizes else 0
    if med < MIN_PHOTO_BYTES:
        return None, names
    n_ph = sum(1 for f in imgs if f.lower().endswith(PHOTO_EXT))
    return (n_ph, len(imgs) - n_ph, med), names


def _survey_prefix(name):
    """'2026_138_OPP' -> '2026_138_' (the survey part shared by its sibling folders), else None."""
    return name.rsplit("_", 1)[0] + "_" if "_" in name else None


def same_flight_folders(doc_path, max_siblings=3000):
    r"""Photo folders of the same flight in neighbouring survey folders, the usual PV_PL layout:
        H:\NFS_DB\2026_138_OPP\20260620_085126\20260620_085126.psx       project
        H:\NFS_DB\2026_138_Pan\20260620_085126\20260620_085126_01.JPG    photos
    For the project folder and its parents (3 levels): sibling folders of the same survey
    (same name before the last "_": 2026_138_Pan, 2026_138_Aerial ...) are searched for a folder
    named with the flight's date_time (20260620_085126, 20260620_085126_M3T ...), up to 2 levels
    below; in other sibling folders only <sibling>\<date_time> is checked. Direct look-ups only,
    so a large database folder is fast."""
    proj = os.path.dirname(os.path.abspath(doc_path))
    stamps = set(re.findall(r"\d{8}_\d{6}", os.path.basename(doc_path))) | set(re.findall(r"\d{8}_\d{6}", proj))
    out = []
    if not stamps:
        return out
    anc = proj
    for _ in range(3):
        up = os.path.dirname(anc)
        if not up or up == anc:
            break
        pre = _survey_prefix(os.path.basename(anc))
        try:
            sibs = sorted(os.listdir(up))[:max_siblings]
        except Exception:
            sibs = []
        for sib in sibs:
            sp = os.path.join(up, sib)
            if sp == anc or _skip_dir(sib):
                continue
            same = bool(pre) and sib.startswith(pre)
            if not same:
                for st in stamps:
                    if os.path.isdir(os.path.join(sp, st)):
                        out.append(os.path.join(sp, st))
                continue
            try:
                kids = os.listdir(sp)
            except Exception:
                continue
            for k in kids:
                kp = os.path.join(sp, k)
                if any(k.startswith(st) or st in k for st in stamps) and os.path.isdir(kp):
                    out.append(kp)
                    try:                                  # DCIM-like subfolders below it
                        out += [os.path.join(kp, g) for g in os.listdir(kp)
                                if os.path.isdir(os.path.join(kp, g)) and not _skip_dir(g)]
                    except Exception:
                        pass
        anc = up
    return out


def find_photo_folders(doc_path, max_depth=3, max_dirs=4000, max_s=4.0):
    r"""Folders with photos for this project, most likely first. Searched:
      1. the same flight in neighbouring survey folders (see same_flight_folders), e.g. ..._Pan\<date_time>;
      2. the project folder (3 levels down) and its parent folder (2 levels down).
    Folders named with another flight's date_time are left out. Ranked: the project folder first
    ("as usual"), then the same flight next door, then the date/time of the project in the path,
    names like Aerial / Pan / WATER_MASK / DCIM, many large JPG/TIF photos. Folders of small images
    (orthomosaic tiles, crops, masks), Metashape's own folders and result folders are left out.
    Returns [(folder, n_images)]."""
    if not doc_path:
        return []
    proj = os.path.dirname(os.path.abspath(doc_path))
    stamps = set(re.findall(r"\d{8}_\d{6}", os.path.basename(doc_path))) | set(re.findall(r"\d{8}_\d{6}", proj))
    t0 = time.time()
    found, flight = {}, set()
    for d in same_flight_folders(doc_path):
        info, _ = _photo_folder_info(d)
        if info:
            found[d] = info
            flight.add(d)
    seen = set()
    for root, depth_max in ((proj, max_depth), (os.path.dirname(proj), 2)):
        stack = [(root, 0)]
        while stack and len(seen) < max_dirs and time.time() - t0 < max_s:
            d, depth = stack.pop()
            if d in seen:
                continue
            seen.add(d)
            info, names = _photo_folder_info(d)
            if info:
                found[d] = info
            if depth < depth_max:
                for f in sorted(names, reverse=True):
                    sub = os.path.join(d, f)
                    if not _skip_dir(f) and os.path.isdir(sub):
                        stack.append((sub, depth + 1))

    def other_flight(d):          # named with another date_time and not ours: another flight
        st = set(re.findall(r"\d{8}_\d{6}", d))
        return bool(st) and not (st & stamps)
    found = {d: v for d, v in found.items() if not (stamps and other_flight(d))}
    proj_n = os.path.normcase(proj)

    def score(item):
        d, (n_ph, n_png, med) = item
        low = d.lower().replace("\\", "/")
        sc = math.log10(max(1, n_ph + n_png))
        if os.path.normcase(d) == proj_n or os.path.normcase(d).startswith(proj_n + os.sep):
            sc += 5               # "as usual": in the project folder
        elif d in flight:
            sc += 4               # the same flight in a neighbouring survey folder (..._Pan/<date_time>)
        if any(st in d for st in stamps):
            sc += 3
        if any(h in os.path.basename(low) for h in FOLDER_HINTS) or \
                any(h in low.split("/")[-2] for h in FOLDER_HINTS if len(low.split("/")) > 1):
            sc += 2
        if "water_mask" in low:
            sc += 1
        if n_ph == 0:
            sc -= 4
        if med < 1500000:
            sc -= 3
        if "/predict/" in low + "/" and "water_mask" not in low:
            sc -= 2
        return -sc
    return [(d, v[0] + v[1]) for d, v in sorted(found.items(), key=score)]


def remembered_folder(doc_path):
    """Photos folder last used for this project (not for another one)."""
    QtCore, _ = _qt()
    try:
        m = json.loads(QtCore.QSettings("PV_PL", APP).value("photos_dirs", "{}") or "{}")
    except Exception:
        m = {}
    return m.get(os.path.normcase(os.path.abspath(doc_path))) if doc_path else None


def remember_folder(doc_path, folder):
    if not doc_path or not folder:
        return
    QtCore, _ = _qt()
    st = QtCore.QSettings("PV_PL", APP)
    try:
        m = json.loads(st.value("photos_dirs", "{}") or "{}")
    except Exception:
        m = {}
    m[os.path.normcase(os.path.abspath(doc_path))] = folder
    st.setValue("photos_dirs", json.dumps(dict(list(m.items())[-200:])))


def missing_photos(chunk):
    """(cameras with a photo, cameras whose photo file is not found)."""
    cams = [c for c in getattr(chunk, "cameras", None) or [] if getattr(c, "photo", None) is not None]
    return len(cams), [c for c in cams if not os.path.isfile(getattr(c.photo, "path", "") or "")]


def chunk_photo_files(chunk):
    """Photo paths of the enabled cameras of a chunk (as stored in the project)."""
    out = []
    for c in RES._regular_cameras(chunk):
        if getattr(c, "photo", None) is None or not getattr(c, "enabled", True):
            continue
        out.append(getattr(c.photo, "path", "") or "")
    return out


def _parts(path):
    return [x.lower() for x in re.split(r"[\\/]+", path or "") if x]


def _index(folder, recursive=True):
    idx = {}
    for p in list_images(folder, recursive):
        idx.setdefault(os.path.basename(p).lower(), []).append(p)
    return idx


def _pick(old, idx):
    """File for a missing photo `old`: same name; with several, the one whose parent folders match
    the old path best. Returns (path or None, ambiguous)."""
    q = _parts(old)
    cand = idx.get(q[-1], []) if q else []
    if len(cand) > 1:
        def tail(p):
            r, n = _parts(p), 0
            while n < min(len(r), len(q)) and r[-1 - n] == q[-1 - n]:
                n += 1
            return n
        best = sorted(cand, key=tail, reverse=True)
        if tail(best[0]) == tail(best[1]):
            return None, True
        cand = best[:1]
    return (cand[0] if cand else None), False


def resolve_files(paths, folder=None):
    """Existing files for the photo paths: a path that exists stays, a missing one is looked up by
    name in `folder` and its subfolders. Nothing in any project is changed.
    Returns (files, still missing paths, ambiguous count)."""
    idx = _index(folder) if folder and os.path.isdir(folder) else {}
    out, miss, amb = [], [], 0
    for p in paths:
        if p and os.path.isfile(p):
            out.append(p)
            continue
        f, a = _pick(p, idx)
        amb += int(a)
        if f:
            out.append(f)
        else:
            miss.append(p)
    return out, miss, amb


def relink_photos(chunk, folder, recursive=True):
    """Points the cameras of `chunk` (the model project only!) whose photo files are missing to files
    of the same name in `folder`. Returns (relinked, still missing, ambiguous)."""
    idx = _index(folder, recursive)
    ok = amb = 0
    for c in missing_photos(chunk)[1]:
        f, a = _pick(c.photo.path, idx)
        amb += int(a)
        if f:
            c.photo.path = f
            ok += 1
    return ok, len(missing_photos(chunk)[1]), amb


def guess_folder(missing_paths, folders, sample=30):
    """Of the candidate folders, the one that has most of the missing photos (by file name); among
    folders with the same names (e.g. Aerial_Images_For_Model and Predict/WATER_MASK hold copies
    with the same names) the one named like the photos' old folder wins."""
    picks = [_parts(p) for p in missing_paths[:: max(1, len(missing_paths) // sample)]]
    picks = [q for q in picks if q]
    names = [q[-1] for q in picks]
    old_dirs = set(q[-2] for q in picks if len(q) > 1)
    best, key = None, (-1, 0)
    for d, _ in folders:
        try:
            have = set(f.lower() for f in os.listdir(d))
        except Exception:
            continue
        h = sum(1 for n in names if n in have)
        k = (int(os.path.basename(os.path.normpath(d)).lower() in old_dirs), h)
        if h and k > key:
            best, key = d, k
    return best if names and key[1] >= 0.5 * len(names) else None


def guess_relink_folder(chunk, folders, sample=30):
    return guess_folder([c.photo.path for c in missing_photos(chunk)[1]], folders, sample)


# =====================================================================
#                        the model project
# =====================================================================
MODEL_TAG = "_Model"


def is_model_project(path):
    return bool(path) and re.search(r"_Model(_|$)", os.path.splitext(os.path.basename(path))[0]) is not None


def model_project_path(doc_path):
    base = os.path.splitext(doc_path)[0]
    return base + MODEL_TAG + ".psx"


def open_project(path, ask_unlock=None):
    """Opens a project as a separate document (not shown in the window). A project left locked by a
    crash is opened with ignore_lock only if ask_unlock(path) says so."""
    d = Metashape.Document()
    try:
        d.open(path)
    except Exception as e:
        if "lock" not in str(e).lower() or ask_unlock is None or not ask_unlock(path):
            raise
        try:
            d.open(path, ignore_lock=True)
        except TypeError:
            d.open(path)
    return d


# =====================================================================
#                              the steps
# =====================================================================
class Runner(object):
    def __init__(self, chunk, o, seal_len, prog, log=print):
        self.chunk, self.o, self.L, self.prog, self.log = chunk, o, seal_len, prog, log
        self.base, self.span, self.step = 0.0, 1.0, ""
        self.t0 = time.time()
        self.times, self.notes = {}, []

    def show(self):
        """Updates our progress window. Only here, between Metashape operations, in the main thread:
        Metashape runs each operation with its own progress window (Cancel there stops it), and
        touching Qt from a Python progress callback of a running operation crashes Metashape 2.3
        ("Recursive repaint detected"). So no progress callback is passed to Metashape."""
        _, QtWidgets = _qt()
        self.prog.setValue(int(self.base * 1000))
        self.prog.setLabelText("%sStep %d of %d: %s\nProgress and Cancel - in Metashape's own window. Elapsed %d min.\n"
                               "The model project is saved after every step."
                               % (getattr(self, "prefix", ""), getattr(self, "idx", 1), getattr(self, "n", 1), self.step,
                                  (time.time() - self.t0) / 60))
        QtWidgets.QApplication.processEvents()
        if self.prog.wasCanceled():
            raise Cancelled()

    def call(self, fn, **kw):
        self.show()
        self.log("Seals Build: %s - %s()" % (self.step, getattr(fn, "__name__", "")))
        return _call_kw(fn, kw, log=self.log)

    # ---- 1
    def photos(self):
        files = self.o.get("photo_files") or []
        if not files:
            raise RuntimeError("No photos to add.")
        self.call(self.chunk.addPhotos, filenames=files)
        self.notes.append("Added %d photos (%s)" % (len(files), self.o.get("photo_source", "")))

    # ---- 2
    def align(self):
        ch, o = self.chunk, self.o
        has_ref = any(getattr(getattr(c, "reference", None), "location", None) is not None for c in ch.cameras)
        redo = any(c.transform is not None for c in ch.cameras)
        self.call(ch.matchPhotos, downscale=o["align_downscale"], generic_preselection=True,
                  reference_preselection=has_ref, keypoint_limit=o["keypoint_limit"],
                  keypoint_limit_per_mpx=o["keypoint_limit_per_mpx"], tiepoint_limit=o["tiepoint_limit"],
                  guided_matching=o["guided_matching"], filter_stationary_points=True, reset_matches=redo)
        self.call(ch.alignCameras, adaptive_fitting=True, reset_alignment=True)
        n_al, n = _aligned(ch)
        self.notes.append("Aligned %d of %d photos" % (n_al, n))
        if n_al == 0:
            raise RuntimeError("No photo was aligned.")

    # ---- 3
    def _optimize(self):
        b = bool(self.o["fit_b1b2"])
        self.call(self.chunk.optimizeCameras, fit_f=True, fit_cx=True, fit_cy=True, fit_b1=b, fit_b2=b,
                  fit_k1=True, fit_k2=True, fit_k3=True, fit_k4=False, fit_p1=True, fit_p2=True,
                  adaptive_fitting=True, tiepoint_covariance=True)

    def clean(self):
        TP = getattr(Metashape, "TiePoints", None) or getattr(Metashape, "PointCloud", None)
        tp = RES._tie_points(self.chunk)
        done = []
        for crit, thr, share in CLEAN:
            try:
                F = TP.Filter()
                F.init(self.chunk, criterion=getattr(TP.Filter, crit))
                vals = sorted(float(v) for v in getattr(F, "values", []) or [])
                if not vals and crit != "ReprojectionError":
                    continue           # no values -> only the fixed reprojection error threshold
                t = thr
                if vals:
                    q = vals[min(len(vals) - 1, int(len(vals) * (1.0 - share)))]
                    t = max(thr, q)
                n0 = len(tp.points)
                F.removePoints(t)
                n1 = len(tp.points)
                done.append("%s > %.3g: %d points" % (crit, t, n0 - n1))
                self._optimize()
            except Cancelled:
                raise
            except Exception as e:
                self.log("Seals Build: tie point filter %s skipped (%s)" % (crit, e))
        if not done:
            self._optimize()
        self.notes.append("Tie points removed: " + ("; ".join(done) if done else "none") +
                          ". Cameras optimized (f, cx, cy, k1-k3, p1, p2%s)." % (", b1, b2" if self.o["fit_b1b2"] else ""))

    # ---- 4
    def depth(self):
        o = self.o
        self.call(self.chunk.buildDepthMaps, downscale=o["dm_downscale"],
                  filter_mode=_enum("FilterMode", o["dm_filter"] + "Filtering" if o["dm_filter"] != "None"
                                    else "NoFiltering"),
                  max_neighbors=o["max_neighbors"], reuse_depth=False)

    # ---- 5
    def mesh(self):
        n, edge, area = face_count(self.chunk, self.o, self.L)
        self.call(self.chunk.buildModel, source_data=_enum("DataSource", "DepthMapsData"),
                  surface_type=_enum("SurfaceType", "Arbitrary"),
                  interpolation=_enum("Interpolation", "EnabledInterpolation"),
                  face_count=_enum("FaceCount", "CustomFaceCount"), face_count_custom=n,
                  vertex_colors=True, volumetric_masks=False, keep_depth=True)
        m = self.chunk.model
        RES.forget_cache()
        e = RES.mesh_edge_m(self.chunk, m)
        try:
            m.label = "Seals site model (%s depth maps, %s)" % (
                dict((v, k) for k, v in DM_Q).get(self.o["dm_downscale"], "x%d" % self.o["dm_downscale"]),
                "%.1f cm" % (e * 100) if e else "%d M faces" % (n / 1e6))
        except Exception:
            pass
        self.notes.append("Mesh: %.1f M faces requested%s; median edge %s"
                          % (n / 1e6, " (site ~%.2f ha)" % (area / 1e4) if area else "",
                             "%.1f cm" % (e * 100) if e else "unknown"))

    # ---- 6
    def ortho(self):
        r = self.o["ortho_cm"] / 100.0
        self.call(self.chunk.buildOrthomosaic, surface_data=_enum("DataSource", "ModelData"),
                  blending_mode=_enum("BlendingMode", "MosaicBlending"), fill_holes=True,
                  ghosting_filter=False, cull_faces=False, refine_seamlines=False, resolution=r)

    def report(self, path):
        _call_kw(self.chunk.exportReport, {"path": path, "title": "Seals: processing report"},
                 required=("path",), log=self.log)


def _save(doc, log=print):
    try:
        if doc.path:
            doc.save()
            return True
    except Exception as e:
        log("Seals Build: project not saved (%s)" % e)
    return False


def _ask_continue(title, text, go, stop="Stop here"):
    return result_box(title, text, [go, stop]) == go


def run(chunk, o, seal_len, steps, prog, ask=_ask_continue, log=print, doc=None, prefix=""):
    """Runs the ticked steps on `chunk` of the model project `doc`, saving `doc` after each step;
    returns (runner, stopped_text or None)."""
    r = Runner(chunk, o, seal_len, prog, log)
    r.prefix = prefix
    total = sum(WEIGHTS[s] for s in steps) or 1.0
    acc = 0.0
    r.n = len(steps)
    for i, s in enumerate(steps):
        r.base, r.span, r.step, r.idx = acc / total, WEIGHTS[s] / total, NAMES[s], i + 1
        acc += WEIGHTS[s]
        try:
            r.show()
        except Cancelled:
            return r, "Stopped by the user before \"%s\"." % NAMES[s]
        if s == "depth":
            g = RES.photo_gsd(chunk)
            if g["gsd_m"]:
                eff = g["gsd_m"] * o["dm_downscale"]
                n = seal_len / eff
                lv = RES.level(n, RES.THR["photo3d"])
                r.notes.append("Photos %.2f cm/px; depth maps %.2f cm/px = %d px per %.2f m seal: %s"
                               % (g["gsd_m"] * 100, eff * 100, n, seal_len, RES.WORDS[lv]))
                if lv == "insufficient":
                    best = seal_len / g["gsd_m"]
                    txt = ("The photos are %.2f cm/px. %s depth maps give %.2f cm/px = %d pixels along a %.2f m "
                           "seal, %s.\n%s\n\nBuild anyway (hours of processing)?"
                           % (g["gsd_m"] * 100, dict((v, k) for k, v in DM_Q).get(o["dm_downscale"], ""),
                              eff * 100, n, seal_len, "too few for 3D measurements (usable from %d)"
                              % RES.THR["photo3d"][1],
                              "Ultra quality would give %d px." % best if o["dm_downscale"] > 1 and
                              RES.level(best, RES.THR["photo3d"]) != "insufficient" else
                              "Even Ultra quality is not enough: the photos were taken from too high."))
                    if not ask("Seals Build", txt, "Build anyway"):
                        return r, "Stopped before the depth maps: the photos are too coarse for 3D."
        t = time.time()
        try:
            getattr(r, s)()
        except Cancelled:
            return r, "Stopped by the user during \"%s\"." % NAMES[s]
        except Exception as e:
            if prog.wasCanceled() or "cancel" in str(e).lower():
                return r, "Stopped during \"%s\"." % NAMES[s]
            raise RuntimeError("%s: %s" % (NAMES[s], e))
        r.times[s] = time.time() - t
        if o["save_steps"] and doc is not None and _save(doc, log):
            log("Seals Build: \"%s\" done, project saved" % NAMES[s])
    return r, None


# =====================================================================
#                                blocks
# =====================================================================
# Many photos (more than block_max): in chunk "00_..." all photos are aligned together (one geometry
# for the whole site) and the depth maps are built once for every photo (they scale with the number
# of photos, not with the area). Then the site is cut into blocks of at most block_max photos; each
# block is a copy of chunk 00 with its depth maps ("01_...", "02_...", like Agisoft's
# split_in_chunks script) and gets its own mesh and orthomosaic - the steps whose memory grows with
# the area. Each block has
#   * a core: its own part of the site; the cores tile the site without gaps or overlaps;
#   * a region (bounding box of the mesh and the orthomosaic) = core + block_overlap_m;
#   * the cameras that cannot see the region disabled (centre farther than half a footprint).
# Edges: since all blocks share one alignment, the same seal has the same coordinates in every
# block. A seal belongs to the block whose core contains its centre: the 2D plugin keeps only those
# seals (the overlap shows the whole seal for 3D even when it sticks out of the core), so over all
# blocks every seal is counted and measured once.
ROLE_KEY, BLOCK_KEY, CORE_KEY = "Seals/role", "Seals/block", "Seals/block_core"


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


def _v3(v):
    import numpy as np
    return np.array([float(v[0]), float(v[1]), float(v[2])])


def ground_frame(chunk):
    """(origin, ex, ey, up) in internal coordinates: ex, ey horizontal, up vertical (at the site),
    origin = region centre; plus the metre scale."""
    import numpy as np
    s = RES.chunk_scale(chunk)
    T = chunk.transform.matrix
    o = _v3(chunk.region.center)
    e0 = _v3(T.mulp(Metashape.Vector(list(o))))
    up_e = e0 / np.linalg.norm(e0)
    p1 = _v3(T.inv().mulp(Metashape.Vector(list(e0 + up_e))))
    up = (p1 - o) / np.linalg.norm(p1 - o)
    R = chunk.region.rot
    axes = [_v3(R * Metashape.Vector(e)) for e in ([1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0])]
    a = min(axes, key=lambda x: abs(float(np.dot(x, up)) / np.linalg.norm(x)))
    ex = a - np.dot(a, up) * up
    ex /= np.linalg.norm(ex)
    ey = np.cross(up, ex)
    return o, ex, ey, up, s


def camera_xy(chunk, frame):
    """[(camera, x m, y m)] of the aligned enabled cameras in the ground frame."""
    import numpy as np
    o, ex, ey, up, s = frame
    out = []
    for c in RES._regular_cameras(chunk):
        if c.transform is None or c.center is None or not getattr(c, "enabled", True):
            continue
        d = _v3(c.center) - o
        out.append((c, float(np.dot(d, ex)) * s, float(np.dot(d, ey)) * s))
    return out


def footprint_m(chunk):
    """Ground footprint of one photo (long side), m."""
    g = RES.photo_gsd(chunk)["gsd_m"]
    try:
        cam = RES._regular_cameras(chunk)[0]
        w = max(int(cam.sensor.width), int(cam.sensor.height))
    except Exception:
        w = 4000
    return g * w if g else 30.0


def split_cells(xy, max_n, grow, min_n=30):
    """k-d split of the camera positions (N x 2, m) into rectangular cores (x0, x1, y0, y1) so that
    no core, grown by `grow` m, holds more than max_n cameras. The outer cores reach the edge of
    the camera area."""
    import numpy as np
    xy = np.asarray(xy, float)
    root = (xy[:, 0].min() - 1.0, xy[:, 0].max() + 1.0, xy[:, 1].min() - 1.0, xy[:, 1].max() + 1.0)

    def count(c, g):
        x0, x1, y0, y1 = c
        return int(((xy[:, 0] >= x0 - g) & (xy[:, 0] <= x1 + g) & (xy[:, 1] >= y0 - g) & (xy[:, 1] <= y1 + g)).sum())
    out = []

    def rec(c, depth):
        x0, x1, y0, y1 = c
        inside = xy[(xy[:, 0] >= x0) & (xy[:, 0] <= x1) & (xy[:, 1] >= y0) & (xy[:, 1] <= y1)]
        n = count(c, grow)
        if n <= max_n or len(inside) < 2 * min_n or depth > 14:
            out.append(c)
            return
        parts = int(math.ceil(n / float(max_n)))      # split so that the blocks come out near max_n
        q = (parts // 2) / float(parts)
        ax = 0 if x1 - x0 >= y1 - y0 else 1
        m = float(np.quantile(inside[:, ax], q))
        if ax == 0:
            rec((x0, m, y0, y1), depth + 1); rec((m, x1, y0, y1), depth + 1)
        else:
            rec((x0, x1, y0, m), depth + 1); rec((x0, x1, m, y1), depth + 1)
    rec(root, 0)
    # cores in reading order: rows from north (larger y) to south, west to east
    out.sort(key=lambda c: (-round((c[2] + c[3]) / 2.0 / 10.0), (c[0] + c[1]) / 2.0))
    return out, root


def _to_crs(chunk, frame, x, y, z=0.0):
    """Ground-frame metres -> chunk CRS coordinates (x, y)."""
    o, ex, ey, up, s = frame
    p = o + (ex * x + ey * y + up * z) / s
    g = chunk.transform.matrix.mulp(Metashape.Vector(list(p)))
    v = chunk.crs.project(g)
    return float(v[0]), float(v[1])


def block_chunks(doc):
    out = [c for c in getattr(doc, "chunks", None) or [] if meta_get(c, BLOCK_KEY)]
    return sorted(out, key=lambda c: c.label)


def all_chunk(doc):
    """The chunk with all photos (alignment) of a model project, or the first chunk."""
    chs = list(getattr(doc, "chunks", None) or [])
    for c in chs:
        if meta_get(c, ROLE_KEY) == "all":
            return c
    rest = [c for c in chs if not meta_get(c, BLOCK_KEY)]
    return rest[0] if rest else (chs[0] if chs else None)


def make_blocks(doc, chunk0, o, log=print):
    """Cuts the aligned chunk0 (with its depth maps) into block chunks (copies). Returns them."""
    import numpy as np
    frame = ground_frame(chunk0)
    oo, ex, ey, up, s = frame
    cams = camera_xy(chunk0, frame)
    xy = np.array([[x, y] for _, x, y in cams])
    fp = footprint_m(chunk0)
    ov = float(o["block_overlap_m"])
    cells, root = split_cells(xy, int(o["block_max"]), ov)
    # vertical extent from the tie points
    zs = []
    tp = RES._tie_points(chunk0)
    try:
        pts = tp.points
        for i in range(0, len(pts), max(1, len(pts) // 20000)):
            c = pts[i].coord
            w = RES._w(c)
            zs.append(float(np.dot(_v3([c[0] / w, c[1] / w, c[2] / w]) - oo, up)) * s)
    except Exception:
        pass
    z0, z1 = (np.percentile(zs, 0.5) - 10.0, np.percentile(zs, 99.5) + 10.0) if zs else (-50.0, 50.0)
    stem = os.path.splitext(os.path.basename(getattr(doc, "path", "") or ""))[0]
    stem = re.sub(r"_Model.*$", "", stem)
    base = stem or re.sub(r"^00_", "", chunk0.label or "Chunk").replace(" (all photos)", "")
    if not meta_get(chunk0, ROLE_KEY):
        meta_set(chunk0, ROLE_KEY, "all")
        chunk0.label = "00_%s (all photos)" % base
    far = 1000.0                                      # outer cores reach "everything beyond"
    out = []
    for i, (x0, x1, y0, y1) in enumerate(cells, 1):
        outer = [x0 <= root[0] + 1e-6, x1 >= root[1] - 1e-6, y0 <= root[2] + 1e-6, y1 >= root[3] - 1e-6]
        # region: core + overlap (+ the ground seen beyond the outermost cameras)
        ext = [ov + (0.6 * fp if outer[0] else 0), ov + (0.6 * fp if outer[1] else 0),
               ov + (0.6 * fp if outer[2] else 0), ov + (0.6 * fp if outer[3] else 0)]
        rx0, rx1, ry0, ry1 = x0 - ext[0], x1 + ext[1], y0 - ext[2], y1 + ext[3]
        blk = _call_kw(chunk0.copy, {"keypoints": False}, required=(), log=log)   # with depth maps
        blk.label = "%02d_%s" % (i, base)
        r = blk.region
        cx, cy, cz = (rx0 + rx1) / 2.0, (ry0 + ry1) / 2.0, (z0 + z1) / 2.0
        r.center = Metashape.Vector(list(oo + (ex * cx + ey * cy + up * cz) / s))
        r.size = Metashape.Vector([(rx1 - rx0) / s, (ry1 - ry0) / s, (z1 - z0) / s])
        r.rot = Metashape.Matrix([[ex[0], ey[0], up[0]], [ex[1], ey[1], up[1]], [ex[2], ey[2], up[2]]])
        blk.region = r
        # cameras that can see the region (the others are skipped by the mesh and the orthomosaic)
        n_core = int(((xy[:, 0] >= x0 - ov) & (xy[:, 0] <= x1 + ov) & (xy[:, 1] >= y0 - ov) & (xy[:, 1] <= y1 + ov)).sum())
        n_on = 0
        for c in RES._regular_cameras(blk):
            if c.center is None:
                continue
            d = _v3(c.center) - oo
            x, y = float(np.dot(d, ex)) * s, float(np.dot(d, ey)) * s
            on = rx0 - 0.6 * fp <= x <= rx1 + 0.6 * fp and ry0 - 0.6 * fp <= y <= ry1 + 0.6 * fp
            c.enabled = bool(on)
            n_on += int(on)
        # core polygon (chunk CRS) for counting; outer sides reach far
        cx0, cx1 = (x0 - far if outer[0] else x0), (x1 + far if outer[1] else x1)
        cy0, cy1 = (y0 - far if outer[2] else y0), (y1 + far if outer[3] else y1)
        ring = [_to_crs(blk, frame, x, y) for x, y in ((cx0, cy0), (cx1, cy0), (cx1, cy1), (cx0, cy1))]
        meta_set(blk, BLOCK_KEY, "%d/%d" % (i, len(cells)))
        meta_set(blk, CORE_KEY, json.dumps({"crs": blk.crs.wkt, "ring": ring}))
        try:
            if blk.shapes is None:
                blk.shapes = Metashape.Shapes()
                blk.shapes.crs = blk.crs
            g = blk.shapes.addGroup()
            g.label = "Block %02d core (seals counted here)" % i
            sh = blk.shapes.addShape()
            sh.group = g
            sh.label = "block_%02d_core" % i
            sh.geometry = Metashape.Geometry.Polygon([Metashape.Vector([x, y]) for x, y in ring + ring[:1]])
        except Exception as e:
            log("Seals Build: block core shape not added (%s)" % e)
        meta_set(blk, "Seals/block_photos", n_core)
        log("Seals Build: block %s - %d photos (%d used for its edges), core %.0f x %.0f m"
            % (blk.label, n_core, n_on, x1 - x0, y1 - y0))
        out.append(blk)
    return out


def block_core(chunk):
    """Core polygon of a block chunk: (crs wkt, [(x, y), ...]) or None."""
    v = meta_get(chunk, CORE_KEY)
    if not v:
        return None
    try:
        d = json.loads(v)
        return d["crs"], [tuple(p) for p in d["ring"]]
    except Exception:
        return None


def estimate_blocks(n_photos, o):
    if not o["block_max"] or n_photos <= o["block_max"]:
        return 1
    return int(math.ceil(n_photos * 1.15 / float(o["block_max"])))


def build(doc, chunk0, o, seal_len, steps, prog, ask=_ask_continue, log=print):
    """Whole build in the model project. Photos, alignment (and, for blocks, the depth maps) in chunk0;
    with at most block_max photos everything else in chunk0 too, otherwise mesh and orthomosaic in
    blocks (see make_blocks). Returns (results [(chunk, runner)], stopped text or None)."""
    base = [s for s in steps if s in ("photos", "align", "clean")]
    res = []
    if base:
        r, stopped = run(chunk0, o, seal_len, base, prog, ask, log, doc)
        res.append((chunk0, r))
        if stopped:
            return res, stopped
    blocks = block_chunks(doc)
    n_al = _aligned(chunk0)[0]
    if not blocks and not (o["block_max"] and n_al > o["block_max"]):
        dense = [s for s in steps if s in ("depth", "mesh", "ortho")]
        if dense:
            r, stopped = run(chunk0, o, seal_len, dense, prog, ask, log, doc)
            res.append((chunk0, r))
            return res, stopped
        return res, None
    if not blocks:
        if "depth" in steps or getattr(chunk0, "depth_maps", None) is None:
            r, stopped = run(chunk0, o, seal_len, ["depth"], prog, ask, log, doc,
                             prefix="All %d photos (blocks come next). " % n_al)
            res.append((chunk0, r))
            if stopped:
                return res, stopped
        if not ("mesh" in steps or "ortho" in steps):
            return res, None
        blocks = make_blocks(doc, chunk0, o, log)
        meta_set(chunk0, ROLE_KEY, "all")
        _save(doc, log)
    answers = {}

    def ask_once(title, text, go):
        if go not in answers:
            answers[go] = ask(title, text, go)
        return answers[go]
    for k, blk in enumerate(blocks, 1):
        p = plan(blk, o, seal_len)
        todo = ["depth"] if getattr(blk, "depth_maps", None) is None else []
        todo += [s for s in ("mesh", "ortho") if s in steps and (p[s][0] or todo)]
        if not todo:
            continue
        r, stopped = run(blk, o, seal_len, todo, prog, ask_once, log, doc,
                         prefix="Block %d of %d (%s). " % (k, len(blocks), blk.label))
        res.append((blk, r))
        if stopped:
            return res, stopped
    return res, None


# =====================================================================
#                              dialog
# =====================================================================
def _results_folder(project_path, stamp):
    root = os.path.splitext(project_path)[0] + "_seals" if project_path else \
        os.path.join(os.path.expanduser("~"), "Seals_results")
    path = os.path.join(root, "Build_%s" % stamp.strftime("%Y-%m-%d_%H-%M-%S"))
    os.makedirs(path, exist_ok=True)
    return path


def show_dialog():
    QtCore, QtWidgets = _qt()
    title = "Seals Build"
    parent = main_window()
    cur = Metashape.app.document
    cur_chunk = cur.chunk
    o = load_opts(APP, DEFAULTS)
    seal_len = RES.seal_length_m()
    action = {"do": None}

    # ---------- where to build: never in the open project (unless it is a model project itself)
    if is_model_project(cur.path):
        mode, target, wdoc, wchunk = "this", cur.path, cur, all_chunk(cur) or cur_chunk
    else:
        if not cur.path:
            message(title, "Save the project first (File > Save).\n\nThe model is built in a separate project next "
                           "to it, <name>%s.psx; this project is not changed." % MODEL_TAG, warning=True)
            return
        target = model_project_path(cur.path)
        if os.path.exists(target):
            try:
                wdoc = open_project(target, lambda p: result_box(
                    title, "The model project is locked (left so by a crash, or open in another Metashape "
                           "window):\n%s\n\nOpen it anyway?" % p, ["Open anyway"]) == "Open anyway")
            except Exception as e:
                message(title, "Cannot open the model project\n%s\n%s" % (target, e), warning=True)
                return
            wchunk = all_chunk(wdoc)
            mode = "existing"
        else:
            mode, wdoc, wchunk = "new", None, None
    open_files = chunk_photo_files(cur_chunk) if (cur_chunk is not None and mode != "this") else []
    open_missing = [p for p in open_files if not os.path.isfile(p)]
    need_photos = wchunk is None or not RES._regular_cameras(wchunk)
    state = {"relink_dir": None}

    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("Seals Build: 3D model for seal measurements")
    top = QtWidgets.QVBoxLayout(dlg)
    lb_proj = QtWidgets.QLabel()
    lb_proj.setWordWrap(True)
    lb_proj.setTextFormat(QtCore.Qt.RichText)
    top.addWidget(lb_proj)
    lb_head = QtWidgets.QLabel()
    lb_head.setWordWrap(True)
    lb_head.setTextFormat(QtCore.Qt.RichText)
    bt_find = QtWidgets.QPushButton("Find photos...")
    bt_find.setToolTip("Photo files are not at the paths stored in the project (moved, other drive or computer).\n"
                       "Choose the folder where they are now: files of the same name are found there and in\n"
                       "its subfolders. The open project is not changed.")
    rowh = QtWidgets.QHBoxLayout(); rowh.addWidget(lb_head, 1); rowh.addWidget(bt_find)
    top.addLayout(rowh)
    gr = QtWidgets.QGroupBox("Resolution")
    vr = QtWidgets.QVBoxLayout(gr)
    lb_res = QtWidgets.QLabel()
    lb_res.setWordWrap(True)
    lb_res.setTextFormat(QtCore.Qt.RichText)
    vr.addWidget(lb_res)
    top.addWidget(gr)

    form0 = QtWidgets.QFormLayout()
    sp_len = dspin(0.3, 5.0, 0.05, 2, seal_len)
    sp_len.setToolTip("Same value as in the 2D plugin: all resolution limits are per seal length")
    form0.addRow("Typical seal length (as annotated), m:", sp_len)
    top.addLayout(form0)

    gs = QtWidgets.QGroupBox("Steps in the model project (already good enough = unticked; tick to redo)")
    form = QtWidgets.QFormLayout(gs)
    cbs, lbs = {}, {}
    for s in STEPS:
        cbs[s] = QtWidgets.QCheckBox("%d. %s" % (STEPS.index(s) + 1, NAMES[s]))
        lbs[s] = QtWidgets.QLabel()
        lbs[s].setStyleSheet("color: #666")
        form.addRow(cbs[s], lbs[s])
        if s == "photos":
            cb_dir = QtWidgets.QComboBox()
            cb_dir.setMinimumWidth(380)
            cb_dir.setToolTip("The photos of the open project, or a folder with photos (found near the project,\n"
                              "or any other chosen with \"...\").")
            bt_dir = QtWidgets.QPushButton("…")
            cb_rec = QtWidgets.QCheckBox("with subfolders"); cb_rec.setChecked(o["photos_recursive"])
            row = QtWidgets.QHBoxLayout(); row.addWidget(cb_dir, 1); row.addWidget(bt_dir); row.addWidget(cb_rec)
            form.addRow("      photos:", row)
        if s == "align":
            cb_aq = QtWidgets.QComboBox()
            for name, _ in ALIGN_Q:
                cb_aq.addItem(name)
            cb_aq.setCurrentIndex([v for _, v in ALIGN_Q].index(o["align_downscale"])
                                  if o["align_downscale"] in [v for _, v in ALIGN_Q] else 1)
            sp_kp = QtWidgets.QSpinBox(); sp_kp.setRange(1000, 1000000); sp_kp.setSingleStep(10000)
            sp_kp.setValue(o["keypoint_limit"])
            sp_tp = QtWidgets.QSpinBox(); sp_tp.setRange(0, 1000000); sp_tp.setSingleStep(5000)
            sp_tp.setValue(o["tiepoint_limit"])
            cb_guid = QtWidgets.QCheckBox("guided matching"); cb_guid.setChecked(o["guided_matching"])
            row = QtWidgets.QHBoxLayout()
            for w in (cb_aq, QtWidgets.QLabel("key points"), sp_kp, QtWidgets.QLabel("tie points"), sp_tp, cb_guid):
                row.addWidget(w)
            row.addStretch(1)
            form.addRow("      accuracy:", row)
        if s == "clean":
            cb_b = QtWidgets.QCheckBox("also fit b1, b2 (affinity, skew)")
            cb_b.setChecked(o["fit_b1b2"])
            cb_b.setToolTip("On nadir drone flights b1/b2 are poorly determined and can bend the model;\n"
                            "leave off unless the camera really needs them.")
            form.addRow("", cb_b)
        if s == "depth":
            cb_dq = QtWidgets.QComboBox()
            for name, _ in DM_Q:
                cb_dq.addItem(name)
            cb_dq.setCurrentIndex([v for _, v in DM_Q].index(o["dm_downscale"])
                                  if o["dm_downscale"] in [v for _, v in DM_Q] else 0)
            cb_df = QtWidgets.QComboBox()
            for name in DM_F:
                cb_df.addItem(name)
            cb_df.setCurrentIndex(DM_F.index(o["dm_filter"]) if o["dm_filter"] in DM_F else 0)
            row = QtWidgets.QHBoxLayout()
            for w in (cb_dq, QtWidgets.QLabel("filtering"), cb_df):
                row.addWidget(w)
            row.addStretch(1)
            form.addRow("      quality:", row)
        if s == "mesh":
            sp_mesh = dspin(0, 20, 0.1, 1, o["mesh_cm"])
            sp_mesh.setSpecialValueText("auto")
            sp_faces = dspin(1, 500, 5, 0, o["max_faces_m"])
            lb_faces = QtWidgets.QLabel()
            row = QtWidgets.QHBoxLayout()
            for w in (QtWidgets.QLabel("edge, cm"), sp_mesh, QtWidgets.QLabel("max faces, millions"), sp_faces):
                row.addWidget(w)
            row.addStretch(1)
            form.addRow("      mesh:", row)
            form.addRow("", lb_faces)
        if s == "ortho":
            sp_or = dspin(0, 10, 0.1, 2, o["ortho_cm"])
            sp_or.setSpecialValueText("photo resolution")
            form.addRow("      pixel, cm:", sp_or)
    sp_bmax = QtWidgets.QSpinBox(); sp_bmax.setRange(0, 100000); sp_bmax.setSingleStep(100)
    sp_bmax.setValue(o["block_max"]); sp_bmax.setSpecialValueText("no blocks")
    sp_bmax.setToolTip("With more aligned photos than this, depth maps, mesh and orthomosaic are built in blocks:\n"
                       "chunks 01_..., 02_... of the model project. All photos are aligned together first (chunk\n"
                       "00_...), so the blocks share one geometry and their edges match exactly.")
    sp_bov = dspin(0, 100, 1, 0, o["block_overlap_m"])
    sp_bov.setToolTip("Each block's model reaches this far beyond its core, so that a seal on the edge of a core\n"
                      "is complete in that block. At least the length of the largest animal.")
    lb_blk = QtWidgets.QLabel(); lb_blk.setStyleSheet("color: #666"); lb_blk.setWordWrap(True)
    lb_blk.setMinimumHeight(lb_blk.fontMetrics().lineSpacing() * 3 + 4)
    row = QtWidgets.QHBoxLayout()
    for w in (QtWidgets.QLabel("max photos per block"), sp_bmax, QtWidgets.QLabel("overlap, m"), sp_bov):
        row.addWidget(w)
    row.addStretch(1)
    form.addRow("Blocks:", row)
    form.addRow("", lb_blk)
    cb_save = QtWidgets.QCheckBox("save the model project after every step"); cb_save.setChecked(o["save_steps"])
    form.addRow(cb_save)
    cb_rep = QtWidgets.QCheckBox("export Metashape processing report (PDF) at the end"); cb_rep.setChecked(o["report"])
    form.addRow(cb_rep)
    top.addWidget(gs)

    bottom = QtWidgets.QHBoxLayout()
    bt_reload = QtWidgets.QPushButton("Reload code")
    bt_run = QtWidgets.QPushButton("Build")
    bt_run.setDefault(True)
    bt_close = QtWidgets.QPushButton("Close")
    bottom.addWidget(bt_reload); bottom.addStretch(1); bottom.addWidget(bt_run); bottom.addWidget(bt_close)
    top.addLayout(bottom)

    def cur_opts():
        d = dict(o)
        d.update(photos_recursive=cb_rec.isChecked(), align_downscale=ALIGN_Q[cb_aq.currentIndex()][1],
                 keypoint_limit=sp_kp.value(), tiepoint_limit=sp_tp.value(), guided_matching=cb_guid.isChecked(),
                 fit_b1b2=cb_b.isChecked(), dm_downscale=DM_Q[cb_dq.currentIndex()][1],
                 dm_filter=DM_F[cb_df.currentIndex()], mesh_cm=sp_mesh.value(), max_faces_m=sp_faces.value(),
                 ortho_cm=sp_or.value(), save_steps=cb_save.isChecked(), report=cb_rep.isChecked(),
                 block_max=sp_bmax.value(), block_overlap_m=sp_bov.value())
        return d

    existing_blocks = block_chunks(wdoc) if wdoc is not None else []

    def n_source_photos():
        if not need_photos:
            return _aligned(wchunk)[1] if wchunk is not None else 0
        if cb_dir.currentData() == "__open__":
            return len(open_files)
        m = re.match(r"(\d+) images", cb_dir.currentText())
        return int(m.group(1)) if m else 0

    def refresh_blocks(*_):
        if existing_blocks:
            lb_blk.setText("%d blocks already made (%s ... %s); they are kept - to cut differently, delete the "
                           "model project." % (len(existing_blocks), existing_blocks[0].label[:2],
                                               existing_blocks[-1].label[:2]))
            return
        n = n_source_photos()
        k = estimate_blocks(n, cur_opts())
        lb_blk.setText("%d photos: %s" % (n, "one model, no blocks" if k <= 1 else
                       "about %d blocks (exact after alignment). Alignment and depth maps for all photos in "
                       "chunk 00, then mesh and orthomosaic in blocks 01, 02 ...; each seal is counted in "
                       "the block whose core holds its centre." % k))

    def ref_chunk():
        """Chunk whose state is shown: the model project's, or the open one before it exists."""
        return wchunk if wchunk is not None and RES._regular_cameras(wchunk) else cur_chunk

    def refresh_res(*_):
        ch = ref_chunk()
        if ch is None:
            lb_res.setText("No photos yet.")
            return
        if existing_blocks:
            def tag(lv):
                return '<b style="color:%s">%s</b>' % (RES.COLORS[lv], RES.WORDS[lv])
            rows = []
            for b in existing_blocks:
                rb = RES.check(b, sp_len.value())
                e = RES.mesh_edge_m(b, b.model) if getattr(b, "model", None) is not None else None
                rows.append("%s: 2D %s, 3D %s%s" % (b.label, tag(rb.level2d), tag(rb.level3d),
                                                    " (mesh edges %.1f cm)" % (e * 100) if e else ""))
            g = RES.photo_gsd(ch)["gsd_m"]
            lb_res.setText("<i>model project, %d blocks</i>%s<br>%s" % (
                len(existing_blocks), " - photos %.2f cm/px" % (g * 100) if g else "", "<br>".join(rows)))
            lb_faces.setText("")
            return
        which = ("model project" if ch is wchunk else
                 "open project (photo resolution from its alignment; its model and orthomosaic are not used)")
        rep = RES.check(ch, sp_len.value())
        lb_res.setText("<i>%s:</i><br>%s" % (which, rep.html()))
        n, edge, area = face_count(ch, cur_opts(), sp_len.value())
        tgt = mesh_target_m(cur_opts(), sp_len.value())
        if area:
            lb_faces.setText("target %.1f cm edges; site ~%.2f ha -> %.1f M faces%s"
                             % (tgt * 100, area / 1e4, n / 1e6,
                                " (limited: edges ~%.1f cm)" % (edge * 100) if edge and edge > tgt * 1.05 else ""))
        else:
            lb_faces.setText("target %.1f cm edges; up to %.0f M faces (site area known after alignment)"
                             % (tgt * 100, n / 1e6))

    def refresh_plan():
        if need_photos:
            p = dict((s, (True, "")) for s in STEPS)
            p["photos"] = (True, "the model project has no photos yet")
        else:
            p = plan(wchunk, cur_opts(), sp_len.value())
            if existing_blocks:
                for st in ("depth", "mesh", "ortho"):
                    need = [b.label[:2] for b in existing_blocks if plan(b, cur_opts(), sp_len.value())[st][0]
                            or (getattr(b, "model", None) is None and getattr(b, "depth_maps", None) is None)]
                    p[st] = (bool(need), "blocks %s" % ", ".join(need) if need else "done in all blocks")
        for s in STEPS:
            cbs[s].blockSignals(True)
            cbs[s].setChecked(p[s][0])
            cbs[s].blockSignals(False)
            lbs[s].setText(p[s][1])
        cbs["photos"].setEnabled(need_photos)
        for w in (cb_dir, bt_dir, cb_rec):
            w.setEnabled(need_photos)

    def add_folder(d, n=None, select=True):
        d = os.path.normpath(d)
        for i in range(cb_dir.count()):
            if cb_dir.itemData(i) == d:
                if select:
                    cb_dir.setCurrentIndex(i)
                return
        if n is None:
            n = len(list_images(d))
        shown = d
        try:
            rel = os.path.relpath(d, os.path.dirname(cur.path))
            if rel.count("..") <= 3:
                shown = rel
        except ValueError:          # another drive
            pass
        cb_dir.addItem("%d images - %s" % (n, shown), d)
        cb_dir.setItemData(cb_dir.count() - 1, d, QtCore.Qt.ToolTipRole)
        if select:
            cb_dir.setCurrentIndex(cb_dir.count() - 1)

    def open_source_text():
        if not open_missing:
            return "%d photos of the open project" % len(open_files)
        files, miss, _ = resolve_files(open_files, state["relink_dir"])
        if not miss:
            return "%d photos of the open project (%d moved files found)" % (len(open_files), len(open_missing))
        return "%d photos of the open project - %d files NOT FOUND" % (len(open_files), len(miss))

    def refresh_head():
        if mode == "this":
            lb_proj.setText("Building in this model project:<br><b>%s</b>" % target)
        else:
            lb_proj.setText("The open project is <b>not changed</b>. Model project%s:<br><b>%s</b>"
                            % (" (exists, the missing steps are added to it)" if mode == "existing"
                               else " (new, created on Build)", target))
        miss_w = missing_photos(wchunk)[1] if wchunk is not None else []
        if need_photos and cb_dir.currentData() == "__open__" and open_missing:
            files, miss, _ = resolve_files(open_files, state["relink_dir"])
            if miss:
                lb_head.setText("<b style=\"color:#c62828\">%d of %d photo files of the open project are not "
                                "found</b>, e.g. %s" % (len(miss), len(open_files), miss[0]))
            else:
                lb_head.setText("Photos of the open project: %d moved files found in %s"
                                % (len(open_missing), state["relink_dir"]))
            bt_find.setVisible(bool(miss))
            i = cb_dir.findData("__open__")
            if i >= 0:
                cb_dir.setItemText(i, open_source_text())
        elif miss_w:
            lb_head.setText("<b style=\"color:#c62828\">%d of %d photo files of the model project are not "
                            "found</b>, e.g. %s" % (len(miss_w), missing_photos(wchunk)[0], miss_w[0].photo.path))
            bt_find.setVisible(True)
        else:
            n_al, n_cam = _aligned(wchunk) if wchunk is not None else (0, 0)
            lb_head.setText("Model project: %d photos, %d aligned." % (n_cam, n_al) if wchunk is not None
                            and n_cam else "")
            bt_find.setVisible(False)

    def find_photos():
        if need_photos and cb_dir.currentData() == "__open__":
            missing = open_missing
        else:
            missing = [c.photo.path for c in missing_photos(wchunk)[1]] if wchunk is not None else []
        start = guess_folder(missing, folders) or (folders[0][0] if folders else os.path.dirname(cur.path))
        d = QtWidgets.QFileDialog.getExistingDirectory(dlg, "Folder with the photos (subfolders are searched too)",
                                                       start or "")
        if not d:
            return
        if need_photos and cb_dir.currentData() == "__open__":
            state["relink_dir"] = d
            files, miss, amb = resolve_files(open_files, d)
            message(title, "Found %d of %d moved photos in %s.%s%s\nThe open project is not changed: the model "
                    "project gets the photos from there." % (len(open_missing) - len(miss), len(open_missing), d,
                                                             "\n%d still not found." % len(miss) if miss else "",
                                                             "\n%d names occur several times there." % amb if amb else ""),
                    warning=bool(miss))
        else:
            ok, still, amb = relink_photos(wchunk, d, recursive=True)
            message(title, "Model project: found %d photos in %s.%s%s" % (
                ok, d, "\n%d still not found." % still if still else "\nAll photo files are found now.",
                "\n%d names occur several times there and were left alone." % amb if amb else ""),
                warning=bool(still))
        remember_folder(cur.path, d)
        refresh_head()

    def cascade(s):
        def f(on):
            if on:
                for t in STEPS[STEPS.index(s) + 1:]:
                    if s != "photos" or t == "align":
                        cbs[t].setChecked(True)
        return f

    def browse():
        d = QtWidgets.QFileDialog.getExistingDirectory(dlg, "Photos folder", (cb_dir.currentData() or "").replace(
            "__open__", "") or os.path.dirname(cur.path))
        if d:
            add_folder(d)

    # ---------- photo sources
    folders = find_photo_folders(cur.path) if (need_photos or open_missing or
                                                (wchunk is not None and missing_photos(wchunk)[1])) else []
    if open_files:
        cb_dir.addItem("", "__open__")
        cb_dir.setItemText(0, open_source_text())
    if open_missing:
        state["relink_dir"] = guess_folder(open_missing, folders)
        if open_files:
            cb_dir.setItemText(0, open_source_text())
    mem = remembered_folder(cur.path)
    if mem and os.path.isdir(mem):
        add_folder(mem, select=False)
    for d, n in folders[:15]:
        add_folder(d, n, select=False)
    if cb_dir.count():
        cb_dir.setCurrentIndex(0)

    for s in STEPS:
        cbs[s].toggled.connect(cascade(s))
    sp_len.valueChanged.connect(refresh_res)
    sp_bmax.valueChanged.connect(refresh_blocks)
    cb_dir.currentIndexChanged.connect(refresh_blocks)
    for w in (sp_mesh, sp_faces):
        w.valueChanged.connect(refresh_res)
    cb_dir.currentIndexChanged.connect(lambda *_: refresh_head())
    bt_dir.clicked.connect(browse)
    bt_find.clicked.connect(find_photos)
    bt_reload.clicked.connect(lambda: (action.update(do="reload"), dlg.reject()))
    bt_run.clicked.connect(lambda: (action.update(do="build"), dlg.accept()))
    bt_close.clicked.connect(dlg.reject)
    refresh_plan()
    refresh_head()
    refresh_res()
    refresh_blocks()
    exec_dialog(dlg)
    if action["do"] == "reload":
        reload_code()
        sys.modules[__name__].show_dialog()
        return
    if action["do"] != "build":
        return

    # ---------- build
    o = cur_opts()
    seal_len = sp_len.value()
    save_opts(APP, o)
    try:
        QtCore.QSettings("PV_PL", "SealsCPU").setValue("seal_len_m", seal_len)
    except Exception:
        pass
    steps = [s for s in STEPS if cbs[s].isChecked()]
    if not steps:
        message(title, "Nothing to do: all steps are unticked.")
        return
    if existing_blocks and set(steps) & {"photos", "align", "clean"}:
        message(title, "The model project is already cut into %d blocks from the current alignment.\n"
                       "Re-aligning would not match them: to rebuild from the photos, delete (or rename)\n%s\n"
                       "and run Build again; or untick steps 1-3." % (len(existing_blocks), target), warning=True)
        return
    if need_photos:
        src = cb_dir.currentData()
        if src == "__open__":
            files, miss, _ = resolve_files(open_files, state["relink_dir"])
            if miss:
                message(title, "%d photo files of the open project are not found (e.g. %s).\n\nPress \"Find "
                        "photos...\" and choose the folder where they are now." % (len(miss), miss[0]), warning=True)
                sys.modules[__name__].show_dialog()
                return
            o["photo_files"], o["photo_source"] = files, "the photos of %s" % os.path.basename(cur.path)
        else:
            files = list_images(src, o["photos_recursive"])
            if not files:
                message(title, "No photos in %s." % (src or "(no folder chosen)"), warning=True)
                return
            o["photo_files"], o["photo_source"] = files, src
            remember_folder(cur.path, src)
        if "photos" not in steps:
            steps.insert(0, "photos")
    elif missing_photos(wchunk)[1] and set(steps) & {"align", "depth", "mesh", "ortho"}:
        message(title, "%d photo files of the model project are not found.\n\nPress \"Find photos...\" and "
                "choose the folder where they are now." % len(missing_photos(wchunk)[1]), warning=True)
        sys.modules[__name__].show_dialog()
        return
    if mode == "new":
        try:
            wdoc = Metashape.Document()
            wdoc.save(target)
            wchunk = wdoc.addChunk()
            wchunk.label = (cur_chunk.label if cur_chunk is not None else "Chunk 1") + " (model)"
            if cur_chunk is not None and cur_chunk.crs is not None:
                wchunk.crs = cur_chunk.crs
            wdoc.save()
        except Exception as e:
            message(title, "Cannot create the model project\n%s\n%s" % (target, e), warning=True)
            return
    elif wchunk is None:
        wchunk = wdoc.addChunk()

    prog = make_progress(parent, title)
    prog.show()
    QtWidgets.QApplication.processEvents()
    stamp = datetime.datetime.now()
    try:
        results, stopped = build(wdoc, wchunk, o, seal_len, steps, prog)
    except Exception as e:
        prog.finish()
        import traceback
        traceback.print_exc()
        message(title, "Error: %s\n\nThe model project keeps the steps finished before it%s:\n%s"
                % (e, " (saved)" if o["save_steps"] else "", target), warning=True)
        return
    blocks = block_chunks(wdoc)
    shown = blocks or [wchunk]
    notes, times = [], {}
    for ch, r in results:
        pre = "%s: " % ch.label if blocks else ""
        notes += [pre + n for n in r.notes]
        for st, t in r.times.items():
            times[st] = times.get(st, 0.0) + t
    if o["report"] and not stopped:
        for ch in shown:
            try:
                rp = os.path.splitext(target)[0] + ("_%s" % ch.label[:2] if blocks else "") + "_report.pdf"
                Runner(ch, o, seal_len, prog).report(rp)
                notes.append("Report: %s" % rp)
            except Exception as e:
                notes.append("Report not exported: %s" % e)
    if blocks:
        try:
            wdoc.chunk = blocks[0]
        except Exception:
            pass
    if wdoc is not cur:
        _save(wdoc)
    prog.finish()
    total = sum(times.values())
    lines = [stopped or "Done: %s." % ", ".join(NAMES[s].lower() for s in steps),
             "Model project: %s" % target + ("" if mode == "this" else "  (the open project was not changed)")]
    if blocks:
        lines.append("%d blocks (chunks %s): each seal is counted in the block whose core holds its centre - run "
                     "2D and 3D in each block chunk." % (len(blocks), ", ".join(b.label for b in blocks)))
    for ch in shown:
        lines += ["", ("%s - " % ch.label if blocks else "") + RES.check(ch, seal_len).text()]
    lines += [""] + notes
    lines += ["", "Time: %.1f h (%s)" % (total / 3600.0, ", ".join("%s %.0f min" % (NAMES[s], t / 60)
                                                                  for s, t in times.items()))]
    msg = "\n".join(lines)
    print(msg)
    folder = _results_folder(target, stamp)
    write_text(os.path.join(folder, "summary.txt"), msg)
    if mode == "this":
        actions = ["Detect seals (2D)..."] if getattr(shown[0], "orthomosaic", None) is not None and not stopped else []
    else:
        actions = ["Open the model project"]
    choice = show_results(title, msg, folder, actions)
    if choice == "Detect seals (2D)...":
        from metashape_plugin import plugin_2d
        plugin_2d.show_dialog()
    elif choice == "Open the model project":
        modified = getattr(cur, "modified", None)
        if modified:
            message(title, "The open project has unsaved changes. Save or close it yourself, then open\n%s\n"
                           "(File > Open)." % target, warning=True)
            return
        if modified is None and result_box(title, "Open the model project?\n%s\nUnsaved changes of the open "
                                                  "project would be lost." % target, ["Open"]) != "Open":
            return
        try:
            cur.open(target)
        except Exception as e:
            message(title, "Cannot open %s: %s" % (target, e), warning=True)
