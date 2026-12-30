# -*- coding: utf-8 -*-
"""
3D morphometry of seals from a 2D mask (seal polygon) and a 3D surface (mesh), no Metashape.

Per seal:
  1. the mesh top surface is rasterized to a height grid around the polygon (grid_m, 1 cm);
  2. ground = robust plane fitted to a ring around the seal (ring_in_m..ring_out_m),
     other seals excluded; quality: points, sectors around the seal, MAD, slope;
  3. height above ground inside the mask (holes inpainted, below-ground clipped);
  4. centerline: principal axis, mid-points of the mask in 2 cm bins, smoothed;
  5. cross-sections perpendicular to the centerline every step_m:
     width, height (dorsal ridge), section area, dorsal arc, ellipse girth;
  6. lengths (2D, axis, midline, 3D dorsal), widths/heights at 10..90 %, volumes
     (height field, sections, ellipse sections), dorsal surface, mass estimate.

Coordinates: local metric x (east), y (north), z (up), meters.
Grid convention: cell (r, c) centre = (x0 + (c + .5) g, y1 - (r + .5) g).
"""
import math

import numpy as np

DEFAULTS_3D = {
    "grid_m": 0.01,          # height grid cell
    "ring_in_m": 0.12,       # ground ring: inner offset from the seal outline (skips the mesh "skirt")
    "ring_out_m": 0.45,      # ground ring: outer offset
    "step_m": 0.02,          # cross-section spacing along the body
    "density_kg_m3": 1000.0, # mass = V_hf * density (rough; calibrate on weighed animals)
    "touch_m": 0.05,         # neighbour closer than this -> "touching"
    "fix_rings": True,       # replace section rings that differ from the site template (synthetic rings)
    "fix_tol": 0.30,         # ... by more than this (relative height of the section, both ways)
    "fix_whole_tol": 0.30,   # seal flatter than the typical one of the site by more than this -> whole body synthetic
}

PROFILE_FRACS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)

# site ring template (see build_ring_template / ring_fix_plan)
RING_NB = 20                 # template bins along the body (5 %)
RING_NU = 21                 # samples across a section (-1 = one edge, +1 = the other)
RING_A = 0.7                 # expected height ~ local width^A * max width^(1-A) (chosen by leave-one-out)
RING_S = (0.10, 0.90)        # part of the length where rings may be replaced (tips are too noisy)
RING_CORE = (0.15, 0.85)     # part of the length used for the fatness of a seal
RING_Z_LO, RING_Z_HI = 2.5, 3.0   # tolerance >= this many site spreads (sigma of log k) at that place
RING_MIN_GOOD = 0.35         # fewer good sections than this -> the whole body is synthetic
RING_MIN_RUN = 3             # shortest replaced run, sections
RING_MIN_ABS = 0.02          # and the height must differ by at least this, m
RING_ANCHOR = 5              # good sections on each side of a replaced run that set its level
RING_CAP = 1.0               # replaced sections not higher than this x the highest good section of the seal
RING_BLEND = 3              # sections of smooth transition on each side of a replaced run
RING_MIN_SEALS = 5           # fewer usable seals -> no template
RING_POOL_EXCLUDE = ("below_ground", "mesh_holes", "touching", "no_ground", "synthetic_body")

# oval cross-sections of the back (rings, bodies, V_round): in every section an oval is fitted to the
# measured back - height and place of the top, fullness of each half (2 = ellipse, more = fuller: flatter
# top, steeper sides). It meets the ground exactly at the 2D outline, vertically (never beyond the outline;
# the fat of a lying seal settles down, so it is full near the ground); flat on the ground.
OVAL_P = (2.0, 4.5)          # fullness range of a half
OVAL_FIT = 0.85              # fit on this inner part of each half (the vertical cut at the outline left out)
OVAL_SMOOTH = 2              # ovals smoothed along the body over +-this many sections
OVAL_SIGMA = 4               # irregular seals: the tops of the ovals along the body become one smooth hump
                             # (rise, top, fall), smoothed over this many sections (Gaussian sigma)
OVAL_IRREG = (0.10, 0.05)    # ... only if the tops differ from such a hump by more than this x the height
                             # (seals without / with synthetic rings); smooth seals are good data, kept as is
OVAL_ABRUPT = (0.35, 0.6)    # an end is abrupt if at the tip (a wall) / 4 % of the length from it the back
                             # is this x the height already; only abrupt ends are brought down (OVAL_TIP)
OVAL_TIP = (0.12, 0.06, 0.20)  # abrupt head / tail: comes down to the ground smoothly over this
                               # x length (m limits)

# table columns (after id/label/x/y/lon/lat); see README "3D measurements" for definitions
COLUMNS = (["status", "flags",
            "L_2D_m", "L_axis_m", "L_mid_m", "L_plane_m", "L_3D_dorsal_m",
            "W_2D_m", "W_max_m", "W_max_pos", "W_plane_max_m",
            "H_max_m", "H_max_pos", "H_ridge_max_m", "H_perp_max_m", "H_p99_m", "H_mean_m"]
           + ["W%d_m" % round(f * 100) for f in PROFILE_FRACS] + ["H%d_m" % round(f * 100) for f in PROFILE_FRACS]
           + ["area_m2", "area_plane_m2", "perimeter_m", "A_max_m2", "A_max_pos",
              "V_hf_m3", "V_sec_m3", "V_ell_m3", "V_ratio_ell_hf", "G_ell_max_m", "G_ell_pos",
              "G_dorsal_arc_at_Wmax_m", "S_dorsal_m2", "M_est_kg", "heading_deg", "centerline_rms_m",
              "ground_points", "ground_sectors", "ground_max_sector_gap", "ground_mad_m", "ground_slope_deg",
              "ground_dzdx", "ground_dzdy", "slope_along_deg", "slope_across_deg",
              "ring_valid_frac", "frac_below_ground", "mesh_cover_frac", "mesh_edge_med_m", "n_touching", "min_gap_m",
              "rings_fixed", "rings_fixed_frac", "ring_fatness", "H_max_raw_m", "V_hf_raw_m3", "V_round_m3",
              "back_dev", "back_fixed", "ends_fixed"])


# =====================================================================
#                      mesh -> height grid
# =====================================================================
def read_ply(path):
    """Binary little-endian PLY (Metashape export) -> vertices (n,3) float64, faces (m,3) int64."""
    with open(path, "rb") as f:
        header, props, elems = [], [], []
        while True:
            line = f.readline().decode("ascii", "replace").strip()
            header.append(line)
            if line.startswith("format") and "binary_little_endian" not in line:
                raise ValueError("Only binary little-endian PLY is supported: %s" % line)
            if line.startswith("element"):
                _, name, n = line.split()
                elems.append([name, int(n), []])
            elif line.startswith("property"):
                elems[-1][2].append(line.split()[1:])
            elif line == "end_header":
                break
        tmap = {"char": "i1", "uchar": "u1", "int8": "i1", "uint8": "u1", "short": "<i2", "ushort": "<u2",
                "int16": "<i2", "uint16": "<u2", "int": "<i4", "uint": "<u4", "int32": "<i4", "uint32": "<u4",
                "float": "<f4", "float32": "<f4", "double": "<f8", "float64": "<f8"}
        V = F = None
        for name, n, plist in elems:
            if name == "vertex":
                dt = np.dtype([(p[-1], tmap[p[0]]) for p in plist])
                arr = np.fromfile(f, dtype=dt, count=n)
                V = np.stack([arr["x"], arr["y"], arr["z"]], 1).astype(np.float64)
                vdtype = dt["x"]
                del arr
            elif name == "face":
                # triangles: index list of 3; other lists assumed fixed-size (texcoord 6, others 3)
                fields, counts = [], []
                for k, p in enumerate(plist):
                    if p[0] == "list":
                        size = 6 if "texcoord" in p[-1] else 3
                        fields += [("n%d" % k, tmap[p[1]]), ("v%d" % k, tmap[p[2]], (size,))]
                        counts.append(("n%d" % k, size))
                    else:
                        fields.append(("v%d" % k, tmap[p[0]]))
                dt = np.dtype(fields)
                arr = np.fromfile(f, dtype=dt, count=n)
                for cn, size in counts:
                    if len(arr) and not np.all(arr[cn] == size):
                        raise ValueError("Only triangle meshes are supported")
                ki = [k for k, p in enumerate(plist) if p[0] == "list" and "vertex_ind" in p[-1]]
                F = arr["v%d" % (ki[0] if ki else 0)].astype(np.int32)
                del arr
            else:
                dt = np.dtype([(p[-1], tmap[p[0]]) for p in plist if p[0] != "list"])
                f.seek(n * dt.itemsize, 1)
    read_ply.vertex_dtype = str(vdtype) if V is not None else None
    return V, F


def crop_mesh(V, F, boxes, margin=1.0, cell=1.0, chunk=2000000):
    """Keep only triangles near the seals: centroid within `margin` of any box (x0, y0, x1, y1)."""
    if F is None or len(F) == 0 or not boxes:
        return F
    b = np.asarray(boxes, np.float64)
    gx0, gy0 = b[:, 0].min() - margin - cell, b[:, 1].min() - margin - cell
    nx = int(math.ceil((b[:, 2].max() + margin + cell - gx0) / cell)) + 1
    ny = int(math.ceil((b[:, 3].max() + margin + cell - gy0) / cell)) + 1
    occ = np.zeros((ny, nx), bool)
    for x0, y0, x1, y1 in b:
        occ[int((y0 - margin - gy0) // cell):int((y1 + margin - gy0) // cell) + 1,
            int((x0 - margin - gx0) // cell):int((x1 + margin - gx0) // cell) + 1] = True
    keep = []
    for a in range(0, len(F), chunk):
        f = F[a:a + chunk]
        c = (V[f[:, 0], :2] + V[f[:, 1], :2] + V[f[:, 2], :2]) / 3.0
        ix = np.floor((c[:, 0] - gx0) / cell).astype(np.int64)
        iy = np.floor((c[:, 1] - gy0) / cell).astype(np.int64)
        ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
        ok[ok] = occ[iy[ok], ix[ok]]
        keep.append(f[ok])
    return np.concatenate(keep) if keep else F[:0]


def rasterize_mesh_max(V, F, x0, y1, w, h, g):
    """Top surface (max z) of triangles on a grid; NaN where no triangle covers a cell centre."""
    Z = np.full(h * w, -np.inf)
    if F is None or len(F) == 0:
        return np.full((h, w), np.nan)
    P = V[F]
    U = (P[:, :, 0] - x0) / g - 0.5
    W = (y1 - P[:, :, 1]) / g - 0.5
    Zt = P[:, :, 2]
    u0 = np.floor(U.min(1)).astype(np.int64); u1 = np.ceil(U.max(1)).astype(np.int64)
    v0 = np.floor(W.min(1)).astype(np.int64); v1 = np.ceil(W.max(1)).astype(np.int64)
    keep = (u1 >= 0) & (u0 < w) & (v1 >= 0) & (v0 < h)
    size = np.maximum(u1 - u0, v1 - v0) + 1
    done = ~keep
    for K in (4, 8, 16, 32, 64, 128, 4096):
        sel = np.where(~done & (size <= K))[0]
        done[sel] = True
        if len(sel) == 0:
            continue
        K = int(min(K, max(1, size[sel].max())))
        ou, ov = np.meshgrid(np.arange(K), np.arange(K))
        ou, ov = ou.ravel()[None], ov.ravel()[None]
        step = max(1, 4000000 // (K * K))
        for a in range(0, len(sel), step):
            s = sel[a:a + step]
            cu = u0[s][:, None] + ou
            cv = v0[s][:, None] + ov
            x1, x2, x3 = U[s, 0:1], U[s, 1:2], U[s, 2:3]
            y1_, y2, y3 = W[s, 0:1], W[s, 1:2], W[s, 2:3]
            det = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1_ - y3)
            ok = np.abs(det) > 1e-9
            det = np.where(ok, det, 1.0)
            l1 = ((y2 - y3) * (cu - x3) + (x3 - x2) * (cv - y3)) / det
            l2 = ((y3 - y1_) * (cu - x3) + (x1 - x3) * (cv - y3)) / det
            l3 = 1.0 - l1 - l2
            e = -1e-6
            inside = (l1 >= e) & (l2 >= e) & (l3 >= e) & ok & (cu >= 0) & (cu < w) & (cv >= 0) & (cv < h)
            if not inside.any():
                continue
            z = l1 * Zt[s, 0:1] + l2 * Zt[s, 1:2] + l3 * Zt[s, 2:3]
            np.maximum.at(Z, (cv * w + cu)[inside], z[inside])
    Z = Z.reshape(h, w)
    Z[~np.isfinite(Z)] = np.nan
    return Z


class MeshSurface(object):
    """Height grid provider from a triangle mesh in local metric coordinates."""

    def __init__(self, V, F):
        self.V, self.F = V, F
        P = V[F]
        self.bx0, self.bx1 = P[:, :, 0].min(1), P[:, :, 0].max(1)
        self.by0, self.by1 = P[:, :, 1].min(1), P[:, :, 1].max(1)

    def __call__(self, x0, y1, w, h, g):
        x1, y0 = x0 + w * g, y1 - h * g
        sel = (self.bx1 >= x0) & (self.bx0 <= x1) & (self.by1 >= y0) & (self.by0 <= y1)
        F = self.F[sel]
        if len(F):
            P = self.V[F]
            self.last_edge_med = float(np.median(np.linalg.norm(P[:, 0] - P[:, 1], axis=1)))
        else:
            self.last_edge_med = float("nan")
        return rasterize_mesh_max(self.V, F, x0, y1, w, h, g)


# =====================================================================
#                            helpers
# =====================================================================
def _disk(r_px):
    import cv2
    r = max(1, int(round(r_px)))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _raster(poly_px, shape, ss=4):
    """Polygon -> mask by the cell-centre rule (4x supersampled, >= half of the cell covered)."""
    import cv2
    h, w = shape
    q = (np.asarray(poly_px, np.float64) + 0.5) * ss - 0.5
    m = np.zeros((h * ss, w * ss), np.uint8)
    cv2.fillPoly(m, [np.round(q * 16).astype(np.int32)], 255, lineType=cv2.LINE_8, shift=4)
    return cv2.resize(m, (w, h), interpolation=cv2.INTER_AREA) >= 128


def plane_fit_robust(x, y, z, iters=8):
    A = np.c_[x, y, np.ones_like(x)]
    w = np.ones(len(z), bool)
    coef = np.array([0.0, 0.0, float(np.median(z))])
    mad = 0.0
    for _ in range(iters):
        if w.sum() < 10:
            break
        coef = np.linalg.lstsq(A[w], z[w], rcond=None)[0]
        r = z - A @ coef
        mad = float(np.median(np.abs(r[w] - np.median(r[w])))) * 1.4826
        w_new = np.abs(r) < max(3.0 * mad, 0.01)
        if np.array_equal(w_new, w):
            break
        w = w_new
    return coef, mad, w


def _ramanujan(a, b):
    a, b = np.abs(a), np.abs(b)
    return math.pi * (3 * (a + b) - np.sqrt(np.maximum((3 * a + b) * (a + 3 * b), 0)))


def _runs_containing(mask_row, center):
    """Index range of the run of True values containing `center` (or the longest run)."""
    idx = np.where(mask_row)[0]
    if len(idx) == 0:
        return None
    breaks = np.where(np.diff(idx) > 1)[0]
    starts = np.r_[idx[0], idx[breaks + 1]]
    ends = np.r_[idx[breaks], idx[-1]]
    for a, b in zip(starts, ends):
        if a <= center <= b:
            return a, b
    k = int(np.argmax(ends - starts))
    return starts[k], ends[k]


# =====================================================================
#                         measurement
# =====================================================================
def measure_seal(poly, others, surface, params=None, template=None):
    """poly: (N,2) seal outline, local meters; others: list of neighbour outlines;
    surface(x0, y1, w, h, g) -> height grid (NaN = no data);
    template: site ring template (build_ring_template) - section rings that differ from it are
    replaced by synthetic ones in the height field before the measurements (params["fix_rings"]).
    Returns (metrics dict, profile rows, debug dict)."""
    import cv2
    p = dict(DEFAULTS_3D)
    p.update(params or {})
    g = float(p["grid_m"])
    poly = np.asarray(poly, np.float64)
    margin = p["ring_out_m"] + 0.15
    xmin, ymin = poly.min(0) - margin
    xmax, ymax = poly.max(0) + margin
    W = int(math.ceil((xmax - xmin) / g)); H = int(math.ceil((ymax - ymin) / g))
    x0, y1 = xmin, ymax

    def to_px(P):
        P = np.asarray(P, np.float64)
        return np.stack([(P[:, 0] - x0) / g - 0.5, (y1 - P[:, 1]) / g - 0.5], 1)

    cc, rr = np.meshgrid(np.arange(W), np.arange(H))
    Xg, Yg = x0 + (cc + 0.5) * g, y1 - (rr + 0.5) * g
    M = _raster(to_px(poly), (H, W))
    O = np.zeros((H, W), bool)
    near = []
    for q in others or []:
        q = np.asarray(q, np.float64)
        if q[:, 0].max() < xmin or q[:, 0].min() > xmax or q[:, 1].max() < ymin or q[:, 1].min() > ymax:
            continue
        mq = _raster(to_px(q), (H, W)) & ~M
        if mq.any():
            O |= mq
            near.append(mq)
    Z = surface(x0, y1, W, H, g)
    valid = np.isfinite(Z)
    m = {"status": "ok", "flags": ""}
    flags = []
    n_mask = int(M.sum())
    m["mesh_cover_frac"] = float((valid & M).sum()) / max(1, n_mask)

    # ---------------- ground
    u8 = lambda a: a.astype(np.uint8)
    ring = None
    for k in (1.0, 1.6):
        ring = (cv2.dilate(u8(M), _disk(p["ring_out_m"] * k / g)) > 0) & ~(cv2.dilate(u8(M), _disk(p["ring_in_m"] / g)) > 0)
        ring &= valid & ~(cv2.dilate(u8(O), _disk(p["ring_in_m"] / g)) > 0)
        if ring.sum() >= 50:
            break
    xs, ys, zs = Xg[ring], Yg[ring], Z[ring]
    ring_area = (cv2.dilate(u8(M), _disk(p["ring_out_m"] / g)) > 0) & ~(cv2.dilate(u8(M), _disk(p["ring_in_m"] / g)) > 0)
    m["ring_valid_frac"] = float(ring.sum()) / max(1, int(ring_area.sum()))
    m["ground_points"] = int(len(zs))
    cx, cy = float(poly[:, 0].mean()), float(poly[:, 1].mean())
    if len(zs) >= 30:
        coef, mad, inl = plane_fit_robust(xs, ys, zs)
        ang = np.arctan2(ys[inl] - cy, xs[inl] - cx)
        cnt = np.bincount(((ang + math.pi) / (2 * math.pi) * 12).astype(int) % 12, minlength=12)
        occ = cnt >= 3
        m["ground_sectors"] = int(occ.sum())
        gap, best = 0, 0
        for v in np.r_[occ, occ]:
            gap = 0 if v else gap + 1
            best = max(best, gap)
        m["ground_max_sector_gap"] = int(min(best, 12))
        m["ground_mad_m"] = float(mad)
    else:
        z_ref = float(np.nanpercentile(Z[valid & ~M], 10)) if (valid & ~M).any() else float(np.nanmin(Z)) if valid.any() else 0.0
        coef, mad = np.array([0.0, 0.0, z_ref]), float("nan")
        m.update(ground_sectors=0, ground_max_sector_gap=12, ground_mad_m=float("nan"))
        flags.append("no_ground")
    a, b, c = coef
    m["ground_slope_deg"] = float(math.degrees(math.atan(math.hypot(a, b))))
    m["ground_dzdx"], m["ground_dzdy"] = float(a), float(b)
    hgt = Z - (a * Xg + b * Yg + c)
    m["frac_below_ground"] = float(((hgt < -0.02) & M & valid).sum()) / max(1, n_mask)
    holes = M & ~valid
    hgt_f = np.where(valid, hgt, 0.0).astype(np.float32)
    if holes.any():
        hgt_f = cv2.inpaint(hgt_f, u8(holes), 3, cv2.INPAINT_TELEA)
    hm = np.where(M, np.clip(hgt_f, 0, None), 0.0)

    # ---------------- 2D shape
    m["area_m2"] = float(abs(cv2.contourArea(poly.astype(np.float32))))
    m["perimeter_m"] = float(cv2.arcLength(poly.astype(np.float32).reshape(-1, 1, 2), True))
    (_, _), (rw, rh), _ = cv2.minAreaRect(poly.astype(np.float32) - poly.mean(0).astype(np.float32))
    m["L_2D_m"], m["W_2D_m"] = float(max(rw, rh)), float(min(rw, rh))

    # ---------------- centerline
    P = np.stack([Xg[M], Yg[M]], 1)
    cen = P.mean(0)
    evals, evecs = np.linalg.eigh(np.cov((P - cen).T))
    e1 = evecs[:, 1]
    if e1[0] < 0 or (abs(e1[0]) < 1e-12 and e1[1] < 0):
        e1 = -e1                      # s grows toward azimuth heading_deg (0..180, east half)
    e2 = np.array([-e1[1], e1[0]])
    s = (P - cen) @ e1
    t = (P - cen) @ e2
    st = float(p["step_m"])
    smin, smax = float(s.min()), float(s.max())
    nb = max(2, int(math.ceil((smax - smin) / st)))
    bi = np.clip(((s - smin) / st).astype(int), 0, nb - 1)
    tmin = np.full(nb, np.inf); tmax = np.full(nb, -np.inf)
    np.minimum.at(tmin, bi, t); np.maximum.at(tmax, bi, t)
    ok = np.isfinite(tmin)
    sc = smin + (np.arange(nb) + 0.5) * st
    tmid = np.interp(sc, sc[ok], ((tmin + tmax) / 2)[ok])
    k = max(3, int(round(0.12 / st)) | 1)
    pad = np.r_[np.full(k // 2, tmid[0]), tmid, np.full(k // 2, tmid[-1])]
    tsm = np.convolve(pad, np.ones(k) / k, mode="valid")
    m["centerline_rms_m"] = float(np.sqrt(np.mean((tmid - tsm) ** 2)))
    s_pts = np.r_[smin, sc, smax]
    t_pts = np.r_[tsm[0], tsm, tsm[-1]]
    C = cen + s_pts[:, None] * e1 + t_pts[:, None] * e2
    seg = np.linalg.norm(np.diff(C, axis=0), axis=1)
    arc = np.r_[0, np.cumsum(seg)]
    m["L_axis_m"] = smax - smin + g
    m["L_mid_m"] = float(arc[-1] + g)
    m["heading_deg"] = float(math.degrees(math.atan2(e1[0], e1[1])) % 180.0)

    # resample centerline every step_m (arc length) + tangents/normals
    ns = max(3, int(math.floor(arc[-1] / st)) + 1)
    sa = np.linspace(0, arc[-1], ns)
    Cs = np.stack([np.interp(sa, arc, C[:, 0]), np.interp(sa, arc, C[:, 1])], 1)
    T = np.gradient(Cs, axis=0)
    T /= np.maximum(np.linalg.norm(T, axis=1, keepdims=True), 1e-9)
    N = np.stack([-T[:, 1], T[:, 0]], 1)

    # ---------------- cross-sections
    R = float(np.abs(t).max() + 0.15)
    ds = g / 2.0
    off = np.arange(-R, R + ds / 2, ds)
    SX = Cs[:, 0:1] + off[None] * N[:, 0:1]
    SY = Cs[:, 1:2] + off[None] * N[:, 1:2]
    mapx = ((SX - x0) / g - 0.5).astype(np.float32)
    mapy = ((y1 - SY) / g - 0.5).astype(np.float32)
    Mf = cv2.remap(M.astype(np.float32), mapx, mapy, cv2.INTER_LINEAR, borderValue=0)
    Ms = Mf > 0.5
    c0 = int(np.argmin(np.abs(off)))
    # section geometry from the mask (the 2D outline): run of the body, sub-sample edges, width
    Wk = np.zeros(ns)
    seg_ends = np.zeros((ns, 2), int)
    edges = np.zeros((ns, 2))           # sub-sample edge positions (in sample indices)
    sec_ok = np.zeros(ns, bool)
    for i in range(ns):
        r = _runs_containing(Ms[i], c0)
        if r is None:
            continue
        a_, b_ = r
        seg_ends[i] = (a_, b_)
        sec_ok[i] = True
        # sub-sample edges: where the interpolated mask crosses 0.5
        fa = Mf[i, a_ - 1] if a_ > 0 else 0.0
        fb = Mf[i, b_ + 1] if b_ + 1 < Mf.shape[1] else 0.0
        ea = a_ - (Mf[i, a_] - 0.5) / max(Mf[i, a_] - fa, 1e-6)
        eb = b_ + (Mf[i, b_] - 0.5) / max(Mf[i, b_] - fb, 1e-6)
        Wk[i] = max(eb - ea, 1.0) * ds
        edges[i] = (ea, eb)
    if ns >= 5:  # 3-point smoothing of widths: removes the upward bias of max() from pixel quantization
        Wk = np.convolve(np.r_[Wk[0], Wk, Wk[-1]], np.ones(3) / 3.0, mode="valid")
    s_rel = sa / max(sa[-1], 1e-9)
    dsa = np.gradient(sa) if ns > 1 else np.array([st])

    def section_heights(hm_):
        """Height profiles of the sections from a height field: Hs, ridge height, area, dorsal arc."""
        Hs_ = cv2.remap(hm_.astype(np.float32), mapx, mapy, cv2.INTER_LINEAR, borderValue=0)
        Hk_, Ak_, Dk_ = np.zeros(ns), np.zeros(ns), np.zeros(ns)
        for i in np.nonzero(sec_ok)[0]:
            a_, b_ = seg_ends[i]
            hh = Hs_[i, a_:b_ + 1]
            Hk_[i] = float(hh.max())
            Ak_[i] = float(hh.sum() * ds)
            Dk_[i] = float(np.sum(np.sqrt(ds * ds + np.diff(np.r_[0.0, hh, 0.0]) ** 2)))
        return Hs_, Hk_, Ak_, Dk_

    Hs, Hk, Ak, Dk = section_heights(hm)
    feat = {"s": s_rel, "W": Wk.copy(), "H": Hk.copy(), "valid": sec_ok & (Wk > 2 * ds), "L": float(sa[-1]),
            "shape": _section_shapes(Hs, edges, sec_ok)}
    Hk_raw = Hk.copy()
    m["H_max_raw_m"] = float(hm.max())
    m["V_hf_raw_m3"] = float(hm.sum() * g * g)
    # ---------------- synthetic rings where the section differs from the site template
    plan, fixw = None, None
    if (template is not None and p.get("fix_rings", True) and "no_ground" not in flags
            and m["mesh_cover_frac"] >= 0.6):
        plan = ring_fix_plan(feat, template, p)
        if plan["replace"].any():
            hm, fixw = _apply_ring_fix(hm, M, Xg, Yg, Cs, T, N, st, off, ds, edges, plan)
            hgt_f = np.where(fixw > 0, hm, hgt_f)
            Hs, Hk, Ak, Dk = section_heights(hm)
        if plan["status"] == "whole":
            flags.append("synthetic_body")
        elif plan["replace"].mean() >= 0.10:
            flags.append("rings_fixed")
    _plan_outputs(m, plan)
    kh = max(3, int(round(0.10 / st)) | 1)            # dorsal line smoothed over ~10 cm
    Hpad = np.r_[np.full(kh // 2, Hk[0]), Hk, np.full(kh // 2, Hk[-1])]
    Hsm = np.convolve(Hpad, np.ones(kh) / kh, mode="valid")
    m["L_3D_dorsal_m"] = float(np.sum(np.sqrt(np.diff(sa) ** 2 + np.diff(Hsm) ** 2)) + g)
    iw, ih, ia = int(np.argmax(Wk)), int(np.argmax(Hk)), int(np.argmax(Ak))
    m["W_max_m"], m["W_max_pos"] = float(Wk[iw]), float(s_rel[iw])
    m["H_max_m"], m["H_max_pos"] = float(hm.max()), float(s_rel[ih])
    m["H_ridge_max_m"] = float(Hk[ih])
    inm = hm[M]
    m["H_p99_m"] = float(np.percentile(inm, 99)) if inm.size else 0.0
    m["H_mean_m"] = float(inm.mean()) if inm.size else 0.0
    for f in PROFILE_FRACS:
        m["W%d_m" % round(f * 100)] = float(np.interp(f, s_rel, Wk))
    for f in PROFILE_FRACS:
        m["H%d_m" % round(f * 100)] = float(np.interp(f, s_rel, Hk))
    m["A_max_m2"], m["A_max_pos"] = float(Ak[ia]), float(s_rel[ia])
    m["V_hf_m3"] = float(hm.sum() * g * g)
    ov = _fit_ovals(hm, M, off, ds, edges, sec_ok, mapx, mapy, sa,
                    synthetic=plan is not None and bool(plan["replace"].any()))
    ho = _oval_heights(ov, M, Xg, Yg, Cs, T, N, st, hm.shape)
    m["V_round_m3"] = float(ho.sum() * g * g)
    m["back_dev"], m["back_fixed"] = float(ov["dev"]), int(ov["irregular"])
    m["ends_fixed"] = int(ov["abrupt"][0]) + int(ov["abrupt"][1])
    m["V_sec_m3"] = float(np.sum(Ak * dsa))
    m["V_ell_m3"] = float(np.sum(math.pi / 4.0 * Wk * Hk * dsa))
    m["V_ratio_ell_hf"] = m["V_ell_m3"] / m["V_hf_m3"] if m["V_hf_m3"] > 0 else float("nan")
    G = _ramanujan(Wk / 2.0, Hk / 2.0)
    ig = int(np.argmax(G))
    m["G_ell_max_m"], m["G_ell_pos"] = float(G[ig]), float(s_rel[ig])
    m["G_dorsal_arc_at_Wmax_m"] = float(Dk[iw])
    gy, gx = np.gradient(np.where(M, hgt_f, 0.0), g)
    m["S_dorsal_m2"] = float(np.sum(np.sqrt(1 + gx[M] ** 2 + gy[M] ** 2)) * g * g)
    m["M_est_kg"] = m["V_hf_m3"] * float(p["density_kg_m3"])
    # tilted ground: lengths/heights in the ground plane frame
    ga, gc = a * e1[0] + b * e1[1], a * e2[0] + b * e2[1]
    m["slope_along_deg"] = float(math.degrees(math.atan(ga)))
    m["slope_across_deg"] = float(math.degrees(math.atan(gc)))
    cos_t = 1.0 / math.sqrt(1.0 + a * a + b * b)
    m["L_plane_m"] = float(m["L_axis_m"] * math.sqrt(1.0 + ga * ga))
    m["W_plane_max_m"] = float(m["W_max_m"] * math.sqrt(1.0 + gc * gc))
    m["H_perp_max_m"] = float(m["H_max_m"] * cos_t)
    m["area_plane_m2"] = float(m["area_m2"] / cos_t)
    m["mesh_edge_med_m"] = float(getattr(surface, "last_edge_med", float("nan")))

    # ---------------- neighbours
    touch = cv2.dilate(u8(M), _disk(p["touch_m"] / g)) > 0
    m["n_touching"] = int(sum(1 for q in near if (q & touch).any()))
    if O.any():
        dist = cv2.distanceTransform(u8(~O), cv2.DIST_L2, 3) * g
        edge = M & ~(cv2.erode(u8(M), np.ones((3, 3), np.uint8)) > 0)
        m["min_gap_m"] = float(dist[edge].min()) if edge.any() else float("nan")
    else:
        m["min_gap_m"] = float("nan")

    # ---------------- quality
    if m["mesh_cover_frac"] < 0.9:
        flags.append("mesh_holes")
    if m.get("ground_sectors", 0) < 8:
        flags.append("ground_partial")
    if m.get("ground_mad_m") == m.get("ground_mad_m") and m.get("ground_mad_m", 0) > 0.03:
        flags.append("ground_rough")
    if m["frac_below_ground"] > 0.10:
        flags.append("below_ground")
    if m["n_touching"] > 0:
        flags.append("touching")
    if m["ground_slope_deg"] > 20:
        flags.append("steep")
    if m["mesh_cover_frac"] < 0.6 or "no_ground" in flags:
        m["status"] = "bad"
    elif flags:
        m["status"] = "warn"
    m["flags"] = ",".join(flags)
    m["E_local"], m["N_local"] = cx, cy

    prof = [{"s_m": float(sa[i]), "s_rel": float(s_rel[i]), "width_m": float(Wk[i]), "height_m": float(Hk[i]),
             "section_area_m2": float(Ak[i]), "height_raw_m": float(Hk_raw[i])} for i in range(ns)]
    _plan_profiles(prof, plan)
    feat.update(status=m["status"], flags=[f for f in m["flags"].split(",") if f])
    dbg = {"hm": hm, "M": M, "x0": x0, "y1": y1, "g": g, "Cs": Cs, "N": N, "off": off,
           "iw": iw, "seg_w": seg_ends[iw], "O": O, "coef": (float(a), float(b), float(c)), "Z": Z,
           "Hs": Hs, "seg": seg_ends, "edges": edges, "Hsm": Hsm, "s_rel": s_rel, "poly": poly, "status": m["status"],
           "feat": feat, "fixw": fixw, "ov": ov, "ho": ho,
           "fixed_sec": plan["replace"] if plan is not None else np.zeros(ns, bool)}
    return m, prof, dbg


# =====================================================================
#          site ring template and synthetic section rings
# =====================================================================
def _section_shapes(Hs, edges, valid, nu=RING_NU):
    """Cross-profile of every section resampled edge to edge (u = -1..1), normalised to its maximum."""
    u = np.linspace(-1.0, 1.0, nu)
    out = np.zeros((len(edges), nu))
    cols = np.arange(Hs.shape[1])
    for i in np.nonzero(valid)[0]:
        ea, eb = edges[i]
        pr = np.interp(ea + (u + 1.0) * 0.5 * (eb - ea), cols, Hs[i])
        mx = float(pr.max())
        if mx > 1e-3:
            out[i] = pr / mx
    return out


def _resample(feat, values, grid, flip):
    """Per-section values -> template grid (0..1 along the body), optionally reversed."""
    s, ok = feat["s"], feat["valid"]
    s, v = s[ok], np.asarray(values)[ok]
    if flip:
        s, v = 1.0 - s[::-1], v[::-1]
    if v.ndim == 1:
        return np.interp(grid, s, v)
    return np.stack([np.interp(grid, s, v[:, j]) for j in range(v.shape[1])], 1)


def _width_profile(feat, grid, flip):
    w = _resample(feat, feat["W"], grid, flip)
    return w / max(float(w.max()), 1e-6)


def _match_flip(feat, Tw, grid):
    """True if the seal fits the template better reversed (head/tail by the outline width profile)."""
    a = np.sum((_width_profile(feat, grid, False) - Tw) ** 2)
    b = np.sum((_width_profile(feat, grid, True) - Tw) ** 2)
    return bool(b < a)


def build_ring_template(feats, params=None):
    """Site template of the section rings from the measured seals (status not "bad", no holes /
    below-ground / touching): all seals are turned the same way by the width profile of the outline,
    then for every 5 % of the length: k = section height / (local width^A * max width^(1-A)) (median)
    and the median cross-profile shape. Seals that differ much from the first template are left out
    of the second one. Returns a dict, or None if there are too few seals."""
    p = dict(DEFAULTS_3D)
    p.update(params or {})
    pool = [f for f in feats if f is not None and f.get("status") != "bad"
            and not (set(f.get("flags", [])) & set(RING_POOL_EXCLUDE)) and int(f["valid"].sum()) >= 10]
    n_all = len(pool)
    if n_all < RING_MIN_SEALS:
        return None
    grid = (np.arange(RING_NB) + 0.5) / RING_NB
    tpl = None
    for it in range(2):
        flips = [bool(f["s"][int(np.argmax(f["W"]))] > 0.5) for f in pool]
        for _ in range(4):
            Tw = np.median([_width_profile(f, grid, fl) for f, fl in zip(pool, flips)], 0)
            flips = [_match_flip(f, Tw, grid) for f in pool]
        Tw = np.median([_width_profile(f, grid, fl) for f, fl in zip(pool, flips)], 0)
        K, S = [], []
        for f, fl in zip(pool, flips):
            W = _resample(f, f["W"], grid, fl)
            H = _resample(f, f["H"], grid, fl)
            K.append(H / (np.maximum(W, 0.02) ** RING_A * max(float(W.max()), 1e-3) ** (1 - RING_A)))
            sh = _resample(f, f["shape"], grid, fl)
            S.append(sh[:, ::-1] if fl else sh)
        S = np.median(S, 0)
        S /= np.maximum(S.max(1, keepdims=True), 1e-6)
        K = np.array(K)
        Km = np.median(K, 0)
        # natural spread between seals at every place (each seal's own fatness removed)
        core = (grid >= RING_CORE[0]) & (grid <= RING_CORE[1])
        L = np.log(np.maximum(K, 1e-3) / np.maximum(Km, 1e-3)[None])
        L -= np.median(L[:, core], 1, keepdims=True)
        sig = np.maximum(1.4826 * np.median(np.abs(L - np.median(L, 0)), 0), 0.03)
        tpl = {"grid": grid, "K": Km, "K_p25": np.percentile(K, 25, 0), "K_p75": np.percentile(K, 75, 0),
               "sigma": sig, "shape": S, "Tw": Tw, "n_seals": len(pool), "n_candidates": n_all, "a_exp": RING_A,
               "W_med": float(np.median([float(f["W"].max()) for f in pool])),
               "L_med": float(np.median([float(f.get("L", 1.0)) for f in pool]))}
        if it == 0:
            plans = [ring_fix_plan(f, tpl, p) for f in pool]
            keep = [f for f, pl in zip(pool, plans) if pl["status"] != "whole" and pl["replace"].mean() < 0.15]
            if RING_MIN_SEALS <= len(keep) < len(pool):
                pool = keep
                continue
        break
    # typical fatness of the site (about 1 by construction) and its natural spread between seals
    cs = np.array([ring_fix_plan(f, tpl, p)["c"] for f in pool])
    cs = cs[np.isfinite(cs) & (cs > 0)]
    if len(cs):
        lc = np.log(cs)
        tpl["c_site"] = float(np.exp(np.median(lc)))
        tpl["c_spread"] = float(1.4826 * np.median(np.abs(lc - np.median(lc))))
    else:
        tpl["c_site"], tpl["c_spread"] = 1.0, float("nan")
    return tpl


def _drop_short_runs(b, n):
    b = b.copy()
    i = 0
    while i < len(b):
        if b[i]:
            j = i
            while j < len(b) and b[j]:
                j += 1
            if j - i < n:
                b[i:j] = False
            i = j
        else:
            i += 1
    return b


def ring_fix_plan(feat, tpl, params=None):
    """Which section rings of one seal differ from the site template, and what they should be.
    Expected height of section i = c * k(s_i) * W_i^A * Wmax^(1-A): k from the template (the seal turned
    to match it), W from the outline, c = this seal's own fatness relative to the template, estimated
    on its sections that agree with the template (started from the upper part, because a poor model
    flattens and almost never raises a body). A section is replaced when its height differs from the
    expected one by more than fix_tol (both ways) and by more than RING_MIN_ABS, in runs of at least
    RING_MIN_RUN sections, inside RING_S of the length.
    A seal flattened as a whole - its fatness c lower than the site's typical one by more than fix_whole_tol,
    or too few sections agreeing with the template - gets synthetic rings along the whole body, with
    the typical fatness of the site (status "whole")."""
    p = dict(DEFAULTS_3D)
    p.update(params or {})
    s, W, H, ok = feat["s"], feat["W"], feat["H"], feat["valid"]
    ns = len(s)
    grid = tpl["grid"]
    flip = _match_flip(feat, tpl["Tw"], grid) if ok.sum() >= 5 else False
    s2 = 1.0 - s if flip else s
    E = np.interp(s2, grid, tpl["K"]) * np.maximum(W, 0.02) ** RING_A * max(float(W.max()), 1e-3) ** (1 - RING_A)
    cen = ok & (s2 >= RING_S[0]) & (s2 <= RING_S[1])
    core = ok & (s2 >= RING_CORE[0]) & (s2 <= RING_CORE[1])
    tol = float(p.get("fix_tol", 0.30))
    # tolerance: at least fix_tol (twice that in log upwards: a poor model rarely raises a body),
    # wider where seals of the site naturally differ more (head, flippers)
    sig = np.interp(s2, grid, tpl["sigma"]) if "sigma" in tpl else np.zeros(ns)
    lo = np.minimum(1.0 - tol, np.exp(-RING_Z_LO * sig))
    hi = np.maximum(1.0 / (1.0 - tol) ** 2, np.exp(RING_Z_HI * sig))
    out = {"flip": flip, "c": float("nan"), "expected": np.full(ns, np.nan), "dev": np.full(ns, np.nan),
           "replace": np.zeros(ns, bool), "w": np.zeros(ns), "shape": None, "status": "none", "good_frac": float("nan")}
    if cen.sum() < 5 or core.sum() < 3:
        return out
    r = H / np.maximum(E, 1e-4)
    c = float(np.percentile(r[core], 70))
    for _ in range(4):
        if c <= 1e-6:
            break
        good = core & (r / c >= lo) & (r / c <= hi)
        if good.sum() < 3:
            break
        c = float(np.median(r[good]))
    exp_h = c * E
    d = r / max(c, 1e-6)
    bad = cen & ((d < lo) | (d > hi)) & (np.abs(H - exp_h) > RING_MIN_ABS)
    bad = _drop_short_runs(bad, RING_MIN_RUN)
    # grow every run into the neighbouring sections that are still off by more than half the tolerance
    # in the same direction (the edge of a flattened part is usually flattened too, only less)
    lo2, hi2 = 1.0 - (1.0 - lo) / 2.0, 1.0 + (hi - 1.0) / 2.0
    low_side = d < 1.0
    for _ in range(ns):
        grow = np.zeros(ns, bool)
        grow[1:] |= bad[:-1] & (low_side[:-1] == low_side[1:])
        grow[:-1] |= bad[1:] & (low_side[1:] == low_side[:-1])
        grow &= core & ~bad & np.where(low_side, d < lo2, d > hi2)     # not into head / flippers
        if not grow.any():
            break
        bad |= grow
    good_frac = float((cen & ~bad & (d >= lo) & (d <= hi)).sum()) / float(cen.sum())
    S = np.stack([np.interp(s2, grid, tpl["shape"][:, j]) for j in range(tpl["shape"].shape[1])], 1)
    if flip:
        S = S[:, ::-1]     # reversed seal: its left edge is the template's right edge
    c_site = float(tpl.get("c_site", 1.0))
    if good_frac < RING_MIN_GOOD or c < (1.0 - float(p.get("fix_whole_tol", tol))) * c_site:
        # flattened as a whole: nothing of its own to rely on -> the typical seal of the site with this outline
        out.update(c=c, expected=c_site * E, dev=r / c_site, good_frac=good_frac, replace=ok.copy(),
                   w=ok.astype(np.float64), shape=S, status="whole")
        return out
    if bad.any():
        exp_h = _limit_synthetic(exp_h, E, r, c, H, ok, bad, (d >= lo2) & (d <= hi2))
    out.update(c=c, expected=exp_h, dev=d, good_frac=good_frac)
    w = bad.astype(np.float64)
    for k in range(1, RING_BLEND + 1):
        v = 1.0 - k / (RING_BLEND + 1.0)
        w[:-k] = np.maximum(w[:-k], np.where(bad[k:], v, 0.0))
        w[k:] = np.maximum(w[k:], np.where(bad[:-k], v, 0.0))
    w[~ok] = 0.0
    out.update(replace=bad, w=w, shape=S, status="fixed" if bad.any() else "clean")
    return out


def _limit_synthetic(exp_h, E, r, c, H, ok, bad, fits):
    """Keeps replaced sections in line with the seal's own good part:
    1) level: in every replaced run the fatness goes linearly from the good sections just before the run
       to those just after it (one side only -> that side), never above the seal's fatness c;
    2) height: not above the highest good section of the seal (RING_CAP times it) - a raised head or
       flipper must not make the flattened trunk taller than anything measured on this seal."""
    exp_h = exp_h.copy()
    good = ok & ~bad & fits
    ns = len(exp_h)
    idx = np.nonzero(bad)[0]
    runs = np.split(idx, np.nonzero(np.diff(idx) > 1)[0] + 1) if len(idx) else []
    for run in runs:
        a, b = int(run[0]), int(run[-1])
        left = [i for i in range(a - 1, -1, -1) if good[i]][:RING_ANCHOR]
        right = [i for i in range(b + 1, ns) if good[i]][:RING_ANCHOR]
        cl = float(np.median(r[left])) if left else None
        cr = float(np.median(r[right])) if right else None
        if cl is None and cr is None:
            continue
        cl = cr if cl is None else cl
        cr = cl if cr is None else cr
        t = (run - a) / float(max(b - a, 1))
        cloc = np.minimum(cl + (cr - cl) * t, c)
        exp_h[run] = cloc * E[run]
    if good.any() and RING_CAP:
        cap = RING_CAP * float(np.percentile(H[good], 95))
        exp_h[bad] = np.minimum(exp_h[bad], cap)
    return exp_h


def _apply_ring_fix(hm, M, Xg, Yg, Cs, T, N, st, off, ds, edges, plan):
    """Height field with the synthetic rings: every body cell gets its section (fractional, along the
    centre line) and its place across the section (u = -1..1 between the outline edges); in replaced
    sections the height becomes expected_height * template_shape(u), blended over RING_BLEND sections."""
    rr, cc, j0, j1, a, t = _cell_sections(M, Xg, Yg, Cs, T, N, st)

    def lerp(v):
        return v[j0] * (1 - a) + v[j1] * a
    w = lerp(plan["w"])
    ta, tb = lerp(off[0] + edges[:, 0] * ds), lerp(off[0] + edges[:, 1] * ds)
    u = np.clip(2.0 * (t - ta) / np.maximum(tb - ta, 1e-3) - 1.0, -1.0, 1.0)
    S = plan["shape"]
    nu = S.shape[1]
    uf = (u + 1.0) * 0.5 * (nu - 1)
    u0 = np.floor(uf).astype(np.int64)
    u1 = np.minimum(u0 + 1, nu - 1)
    b = uf - u0
    shp = (S[j0, u0] * (1 - b) + S[j0, u1] * b) * (1 - a) + (S[j1, u0] * (1 - b) + S[j1, u1] * b) * a
    syn = lerp(np.nan_to_num(plan["expected"])) * shp
    new = hm.copy()
    cur = hm[rr, cc]
    new[rr, cc] = cur + w * (syn - cur)
    W = np.zeros_like(hm)
    W[rr, cc] = w
    return new, W


def _plan_outputs(m, plan):
    """Ring template columns of one seal."""
    if plan is None or plan["status"] == "none":
        m.update(rings_fixed=0, rings_fixed_frac=0.0, ring_fatness=float("nan"))
        return
    m.update(rings_fixed=int(plan["replace"].sum()), rings_fixed_frac=float(plan["replace"].mean()),
             ring_fatness=float(plan["c"]))


def _plan_profiles(prof, plan):
    for i, r in enumerate(prof):
        r["height_expected_m"] = float(plan["expected"][i]) if plan is not None else float("nan")
        r["fixed"] = int(plan["replace"][i]) if plan is not None else 0


def annotate_with_plan(m, prof, plan):
    """For a seal measured without the template and needing no replacement: template columns only."""
    _plan_outputs(m, plan)
    _plan_profiles(prof, plan)


def render_template(tpl, px_per_m=500):
    """Picture of the site ring template for the median seal of the site: plan (outline from the
    width profile), side view (expected back height, band = 25-75 % of the seals) and the expected
    section rings at 10..90 % of the length (side by side, same scale)."""
    import cv2
    grid, K, Tw = tpl["grid"], tpl["K"], tpl["Tw"]
    Wm, Lm, A = tpl["W_med"], tpl["L_med"], tpl.get("a_exp", RING_A)
    s = np.linspace(0, 1, 201)
    gx = np.r_[0.0, grid, 1.0]
    Wl = np.interp(s, gx, np.r_[0.0, Tw, 0.0]) * Wm          # tips drawn closed

    def hexp(Kv, ss=s):
        w = np.interp(ss, gx, np.r_[0.0, Tw, 0.0]) * Wm
        return np.interp(ss, grid, Kv) * np.maximum(w, 0.02) ** A * Wm ** (1 - A) * (w > 0)
    H, H25, H75 = hexp(K), hexp(tpl["K_p25"]), hexp(tpl["K_p75"])
    sc = float(px_per_m)
    mx, gap = 40, 14
    u = np.linspace(-1, 1, tpl["shape"].shape[1])
    fr = np.array(PROFILE_FRACS)
    wr = np.interp(fr, gx, np.r_[0.0, Tw, 0.0]) * Wm * sc
    hr = hexp(K, fr) * sc
    wpx = int(max(Lm * sc, wr.sum() + gap * (len(fr) - 1))) + 2 * mx
    hpl = int(Wm * sc) + 30
    hsd = int(max(H75.max(), 0.1) * sc) + 40
    hsec = int(max(hr.max(), 0.05 * sc)) + 60
    img = np.full((40 + hpl + hsd + hsec + 24, wpx, 3), 255, np.uint8)
    X = mx + s * Lm * sc
    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(img, "Site ring template: %d seals, median seal L %.2f m, W %.2f m (all seals turned the same way)"
                % (tpl["n_seals"], Lm, Wm), (8, 22), font, 0.5, (0, 0, 0), 1)
    # plan
    y0 = 40 + hpl // 2
    up = np.stack([X, y0 - Wl / 2 * sc], 1)
    dn = np.stack([X, y0 + Wl / 2 * sc], 1)
    poly = np.round(np.vstack([up, dn[::-1]])).astype(np.int32)
    cv2.fillPoly(img, [poly], (235, 225, 210))
    cv2.polylines(img, [poly], True, (90, 60, 30), 1)
    cv2.putText(img, "plan", (6, 40 + 12), font, 0.4, (90, 90, 90), 1)
    for f in fr:
        xc = int(round(mx + f * Lm * sc))
        cv2.line(img, (xc, y0 - 6), (xc, y0 + 6), (200, 0, 200), 1)
        cv2.putText(img, "%d" % round(f * 100), (xc - 7, y0 + 20), font, 0.33, (150, 0, 150), 1)
    # side view
    yb = 40 + hpl + hsd - 12
    band = np.vstack([np.stack([X, yb - H75 * sc], 1), np.stack([X, yb - H25 * sc], 1)[::-1]])
    cv2.fillPoly(img, [np.round(band).astype(np.int32)], (220, 235, 250))
    cv2.polylines(img, [np.round(np.stack([X, yb - H * sc], 1)).astype(np.int32)], False, (0, 100, 230), 2)
    cv2.line(img, (mx, yb), (int(X[-1]), yb), (120, 120, 120), 1)
    cv2.putText(img, "back height above the ground (band: 25-75 % of the seals)", (6, 40 + hpl + 14),
                font, 0.4, (90, 90, 90), 1)
    # rings, side by side
    yr = 40 + hpl + hsd + hsec - 22
    cv2.putText(img, "section rings at 10 ... 90 % of the length", (6, 40 + hpl + hsd + 14), font, 0.4,
                (90, 90, 90), 1)
    x = float(mx)
    for f, w, h in zip(fr, wr, hr):
        sh = np.array([np.interp(f, grid, tpl["shape"][:, j]) for j in range(len(u))])
        xc = x + w / 2
        top = np.stack([xc + u * w / 2, yr - sh * h], 1)
        ring = np.round(np.vstack([[xc - w / 2, yr], top, [xc + w / 2, yr]])).astype(np.int32)
        cv2.fillPoly(img, [ring], (250, 215, 250))
        cv2.polylines(img, [ring], True, (200, 0, 200), 1)
        cv2.putText(img, "%d%%" % round(f * 100), (int(xc) - 12, yr + 15), font, 0.35, (90, 90, 90), 1)
        x += w + gap
    bar = int(0.5 * sc)
    cv2.line(img, (wpx - mx - bar, img.shape[0] - 8), (wpx - mx, img.shape[0] - 8), (0, 0, 0), 2)
    cv2.putText(img, "0.5 m", (wpx - mx - bar, img.shape[0] - 13), font, 0.35, (0, 0, 0), 1)
    return img


def template_table(tpl):
    """Rows of ring_template.csv: s_rel, k (median, p25, p75), median section shape u=-1..1."""
    u = np.linspace(-1.0, 1.0, tpl["shape"].shape[1])
    head = ["s_rel", "width_rel", "k_median", "k_p25", "k_p75", "sigma_log"] + ["shape_u%+.1f" % v for v in u]
    rows = [[float(tpl["grid"][i]), float(tpl["Tw"][i]), float(tpl["K"][i]), float(tpl["K_p25"][i]),
             float(tpl["K_p75"][i]), float(tpl["sigma"][i])] +
            [float(v) for v in tpl["shape"][i]] for i in range(len(tpl["grid"]))]
    return head, rows


def render_qa(dbg, m, label="", size=220, h_top=0.40):
    """Small picture: height above ground (colour 0..h_top m), outline, centerline (red),
    widest section (magenta); neighbours grey; 0.5 m scale bar."""
    import cv2
    hm, M, g = dbg["hm"], dbg["M"], dbg["g"]
    img = cv2.applyColorMap(np.clip(hm / h_top * 255, 0, 255).astype(np.uint8), cv2.COLORMAP_VIRIDIS)
    img[~M] = (img[~M] * 0.25).astype(np.uint8)
    img[dbg["O"]] = (90, 90, 90)
    to_px = lambda P: np.stack([(P[:, 0] - dbg["x0"]) / g - 0.5, (dbg["y1"] - P[:, 1]) / g - 0.5], 1)
    cs, _ = cv2.findContours(M.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(img, cs, -1, (255, 255, 255), 1)
    cl = to_px(dbg["Cs"])
    cv2.polylines(img, [np.round(cl).astype(np.int32)], False, (0, 0, 255), 1)
    # replaced (synthetic) sections: orange strokes across the body
    fx = dbg.get("fixed_sec")
    if fx is not None and np.any(fx):
        ds_ = dbg["off"][1] - dbg["off"][0]
        for i in np.nonzero(fx)[0]:
            ea, eb = dbg["edges"][i]
            pa = dbg["Cs"][i] + (dbg["off"][0] + ea * ds_) * dbg["N"][i]
            pb = dbg["Cs"][i] + (dbg["off"][0] + eb * ds_) * dbg["N"][i]
            q = np.round(to_px(np.stack([pa, pb]))).astype(int)
            cv2.line(img, tuple(int(v) for v in q[0]), tuple(int(v) for v in q[1]), (0, 140, 255), 1)
    iw = dbg["iw"]; a_, b_ = dbg["seg_w"]
    pa = dbg["Cs"][iw] + dbg["off"][a_] * dbg["N"][iw]
    pb = dbg["Cs"][iw] + dbg["off"][b_] * dbg["N"][iw]
    q = np.round(to_px(np.stack([pa, pb]))).astype(int)
    cv2.line(img, tuple(int(v) for v in q[0]), tuple(int(v) for v in q[1]), (255, 0, 255), 1)
    h, w = img.shape[:2]
    sc = size / float(max(h, w))
    bar = int(round(0.5 / g))
    cv2.line(img, (4, h - 5), (4 + bar, h - 5), (255, 255, 255), max(1, int(round(1 / sc))))
    img = cv2.resize(img, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_NEAREST)
    canvas = np.zeros((size + 34, size, 3), np.uint8)
    canvas[:img.shape[0], :img.shape[1]] = img
    col = {"ok": (120, 220, 120), "warn": (0, 200, 255), "bad": (60, 60, 255)}.get(m.get("status"), (255, 255, 255))
    cv2.putText(canvas, label, (3, size + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.4, col, 1)
    if "synthetic_body" in m.get("flags", ""):
        cv2.putText(canvas, "synthetic", (size - 72, size + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 140, 255), 1)
    elif m.get("rings_fixed"):
        txt = "fixed %d%%" % round(100 * m.get("rings_fixed_frac", 0))
        cv2.putText(canvas, txt, (size - 8 - 7 * len(txt), size + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 140, 255), 1)
    cv2.putText(canvas, "L3D %.2f W %.2f H %.2f V %.3f" % (m["L_3D_dorsal_m"], m["W_max_m"], m["H_max_m"], m["V_hf_m3"]),
                (3, size + 28), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (230, 230, 230), 1)
    return canvas


def qa_sheet(tiles, cols=8):
    """Tiles (same height/width) -> one picture."""
    if not tiles:
        return None
    h, w = tiles[0].shape[:2]
    rows = int(math.ceil(len(tiles) / float(cols)))
    out = np.zeros((rows * h, min(cols, len(tiles)) * w, 3), np.uint8)
    for k, t in enumerate(tiles):
        r, c = divmod(k, cols)
        out[r * h:(r + 1) * h, c * w:(c + 1) * w] = t
    return out


def synthetic_check(slope_deg=10.0, mesh_step=0.02):
    """Half-ellipsoid seal (L 1.2, W 0.4, H 0.25 m) on a tilted plane, as a triangle mesh.
    Returns (measured, expected) dicts - used by tools/selfcheck.py."""
    a, b, c = 0.60, 0.20, 0.25
    ang = math.radians(30.0)
    xs = np.arange(-1.5, 1.5 + 1e-9, mesh_step)
    X, Y = np.meshgrid(xs, xs[::-1])
    u = X * math.cos(ang) + Y * math.sin(ang)
    v = -X * math.sin(ang) + Y * math.cos(ang)
    r = 1 - (u / a) ** 2 - (v / b) ** 2
    Z = math.tan(math.radians(slope_deg)) * X + c * np.sqrt(np.clip(r, 0, None))
    n = len(xs)
    V = np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)
    idx = np.arange(n * n).reshape(n, n)
    q = np.stack([idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel(), idx[1:, 1:].ravel(), idx[1:, :-1].ravel()], 1)
    F = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
    t = np.linspace(0, 2 * math.pi, 120, endpoint=False)
    pu, pv = a * np.cos(t), b * np.sin(t)
    poly = np.stack([pu * math.cos(ang) - pv * math.sin(ang), pu * math.sin(ang) + pv * math.cos(ang)], 1)
    m, _, _ = measure_seal(poly, [], MeshSurface(V, F))
    exp = {"L_axis_m": 2 * a, "W_max_m": 2 * b, "H_max_m": c, "V_hf_m3": 2.0 / 3.0 * math.pi * a * b * c,
           "area_m2": math.pi * a * b, "heading_deg": 60.0, "ground_slope_deg": slope_deg}
    return m, exp



# =====================================================================
#            3D geometry for viewing (shapes and seal bodies)
# =====================================================================
def _ground(dbg, x, y):
    a, b, c = dbg["coef"]
    return a * np.asarray(x) + b * np.asarray(y) + c


def _sample(grid, dbg, x, y, fill=np.nan):
    """Bilinear sample of a grid (cell centres) at local x, y."""
    import cv2
    g = dbg["g"]
    mx = ((np.asarray(x, np.float64) - dbg["x0"]) / g - 0.5).astype(np.float32).reshape(1, -1)
    my = ((dbg["y1"] - np.asarray(y, np.float64)) / g - 0.5).astype(np.float32).reshape(1, -1)
    return cv2.remap(np.asarray(grid, np.float32), mx, my, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_CONSTANT, borderValue=float(fill)).ravel().astype(np.float64)


def _oval(x, p):
    """Half of a superellipse: height (0..1) at x = 0 (top) .. 1 (outline), fullness p (2 = ellipse)."""
    x = np.clip(np.asarray(x, np.float64), 0.0, 1.0)
    return np.power(np.clip(1.0 - np.power(x, p), 0.0, 1.0), 1.0 / np.asarray(p, np.float64))


def _smooth_along(v, ok, k):
    """Moving average along the body over the valid sections (+-k)."""
    out = v.copy()
    idx = np.nonzero(ok)[0]
    for i in idx:
        sel = idx[np.abs(idx - i) <= k]
        out[i] = float(np.mean(v[sel]))
    return out


def _gauss1d(v, sigma):
    r = max(1, int(3 * sigma))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / float(sigma)) ** 2)
    k /= k.sum()
    return np.convolve(np.r_[np.full(r, v[0]), v, np.full(r, v[-1])], k, mode="valid")


def _pava_up(y):
    """Least-squares non-decreasing fit (pool adjacent violators)."""
    vals, wts = [], []
    for v in np.asarray(y, np.float64):
        vals.append(v); wts.append(1)
        while len(vals) > 1 and vals[-2] > vals[-1]:
            v2, w2 = vals.pop(), wts.pop()
            v1, w1 = vals.pop(), wts.pop()
            vals.append((v1 * w1 + v2 * w2) / (w1 + w2)); wts.append(w1 + w2)
    return np.repeat(vals, wts)


def _one_hump(H, ok, sigma=OVAL_SIGMA):
    """Heights along the body as one smooth hump: smoothed, then rising up to the top and falling after
    it (least squares), then smoothed again - no steps between neighbouring rings."""
    idx = np.nonzero(ok)[0]
    if len(idx) < 7:
        return H
    x = H[idx].astype(np.float64)
    med = np.array([np.median(x[max(0, i - 2):i + 3]) for i in range(len(x))])
    xs = _gauss1d(med, 2.0)
    k = int(np.argmax(xs))
    y = np.r_[_pava_up(xs[:k + 1]), _pava_up(xs[k:][::-1])[::-1][1:]]
    out = H.copy()
    out[idx] = _gauss1d(y, sigma)
    return out


def _fit_ovals(hm, M, off, ds, edges, ok, mapx, mapy, sa=None, synthetic=False):
    """Oval of every section fitted to the back: (ta, tb) outline edges, tp place of the top, H height,
    pl / pr fullness of the left / right half; smoothed along the body. If the tops along the body differ
    from one smooth hump by more than OVAL_IRREG (irregular steps between the rings) they are replaced by
    that hump; abrupt ends are marked for the smooth descent to the ground."""
    import cv2
    hn = _extend_nearest(hm, M).astype(np.float32)
    Hs = cv2.remap(hn, mapx, mapy, cv2.INTER_LINEAR, borderValue=0)
    ns = len(edges)
    ta, tb = off[0] + edges[:, 0] * ds, off[0] + edges[:, 1] * ds
    rp, H = np.full(ns, 0.5), np.zeros(ns)
    pl, pr = np.full(ns, OVAL_P[0]), np.full(ns, OVAL_P[0])
    P = np.linspace(OVAL_P[0], OVAL_P[1], 26)
    good = ok & (tb - ta > 0.03)
    for i in np.nonzero(good)[0]:
        t = np.linspace(ta[i], tb[i], 81)
        h = np.interp(t, off, Hs[i])
        hs = np.convolve(np.r_[h[:2], h, h[-2:]], np.ones(5) / 5.0, mode="valid")
        k = 8 + int(np.argmax(hs[8:-8]))
        tp, Hi = t[k], float(hs[k])
        if Hi <= 0.005:
            continue
        rp[i], H[i] = (tp - ta[i]) / (tb[i] - ta[i]), Hi
        for side, lo_side in (("l", True), ("r", False)):
            x = (tp - t) / max(tp - ta[i], 1e-6) if lo_side else (t - tp) / max(tb[i] - tp, 1e-6)
            sel = (t <= tp if lo_side else t >= tp) & (x <= OVAL_FIT)
            if sel.sum() < 4:
                continue
            err = [float(np.sum((h[sel] - Hi * _oval(x[sel], pp)) ** 2)) for pp in P]
            if side == "l":
                pl[i] = P[int(np.argmin(err))]
            else:
                pr[i] = P[int(np.argmin(err))]
    k = OVAL_SMOOTH
    Hraw = np.where(good, H, 0.0)                       # ends are judged on the unsmoothed tops
    H, rp, pl, pr = (_smooth_along(v, good, k) for v in (H, rp, pl, pr))
    rp, pl, pr = (_smooth_along(v, good, 2 * k) for v in (rp, pl, pr))
    H[~good] = 0.0
    dev, irregular, abrupt = 0.0, False, (False, False)
    gi = np.nonzero(good)[0]
    if len(gi) >= 7 and H[good].max() > 0.005:
        hump = _one_hump(H, good)
        Hmax = float(H[good].max())
        srel = np.arange(ns) / float(max(ns - 1, 1))
        core = good & (srel >= 0.1) & (srel <= 0.9)
        dev = float(np.max(np.abs(H - hump)[core]) / Hmax) if core.any() else 0.0
        irregular = dev > OVAL_IRREG[1 if synthetic else 0]
        i4 = max(1, int(round(0.04 * (ns - 1))))
        Hr = Hraw
        abrupt = (bool(Hr[gi[0]] >= OVAL_ABRUPT[0] * Hmax or Hr[min(gi[0] + i4, gi[-1])] >= OVAL_ABRUPT[1] * Hmax),
                  bool(Hr[gi[-1]] >= OVAL_ABRUPT[0] * Hmax or Hr[max(gi[-1] - i4, gi[0])] >= OVAL_ABRUPT[1] * Hmax))
        if irregular:
            H = np.where(good, hump, 0.0)

    return {"ta": ta, "tb": tb, "tp": ta + rp * (tb - ta), "H": H, "pl": pl, "pr": pr, "ok": good,
            "dev": dev, "irregular": irregular, "abrupt": abrupt}


def _cell_sections(M, Xg, Yg, Cs, T, N, st, with_pos=False):
    """Every body cell -> its section (fractional index j0 + a, along the centre line) and its place
    across it (t, along the section normal)."""
    rr, cc = np.nonzero(M)
    P = np.stack([Xg[rr, cc], Yg[rr, cc]], 1)
    ns = len(Cs)
    best = np.zeros(len(P), np.int64)
    bd = np.full(len(P), np.inf)
    for i0 in range(0, ns, 64):
        D = ((P[:, None, :] - Cs[None, i0:i0 + 64, :]) ** 2).sum(2)
        k = np.argmin(D, 1)
        v = D[np.arange(len(P)), k]
        upd = v < bd
        best[upd], bd[upd] = k[upd] + i0, v[upd]
    rel = P - Cs[best]
    jf = best + (rel * T[best]).sum(1) / st                 # along the body, in sections (not clipped)
    j = np.clip(jf, 0, ns - 1)
    j0 = np.floor(j).astype(np.int64)
    j1 = np.minimum(j0 + 1, ns - 1)
    if with_pos:
        return rr, cc, j0, j1, j - j0, (rel * N[best]).sum(1), jf
    return rr, cc, j0, j1, j - j0, (rel * N[best]).sum(1)


def _oval_heights(ov, M, Xg, Yg, Cs, T, N, st, shape):
    """Height field of the body made of the section ovals (interpolated between sections)."""
    ho = np.zeros(shape)
    if not M.any():
        return ho
    rr, cc, j0, j1, a, t, jf = _cell_sections(M, Xg, Yg, Cs, T, N, st, with_pos=True)
    lerp = lambda v: v[j0] * (1 - a) + v[j1] * a
    ta, tb, tp, H, pl, pr = (lerp(ov[k]) for k in ("ta", "tb", "tp", "H", "pl", "pr"))
    left = t < tp
    x = np.where(left, (tp - t) / np.maximum(tp - ta, 1e-6), (t - tp) / np.maximum(tb - tp, 1e-6))
    # abrupt head / tail: comes down to the ground smoothly (sine) over OVAL_TIP of the length
    ns = len(ov["H"])
    lo, hi = min(float(jf.min()), 0.0), max(float(jf.max()), ns - 1.0)
    e = float(np.clip(OVAL_TIP[0] * (hi - lo) * st, OVAL_TIP[1], OVAL_TIP[2])) / st
    ab = ov.get("abrupt", (True, True))
    ramp = lambda d: np.sin(0.5 * math.pi * np.clip(d / e, 0.0, 1.0))
    tip = lambda pos: (ramp(pos - lo) if ab[0] else 1.0) * (ramp(hi - pos) if ab[1] else 1.0)
    ov["Ht"] = ov["H"] * tip(np.arange(len(ov["H"]), dtype=np.float64))      # for the rings
    ho[rr, cc] = H * _oval(x, np.where(left, pl, pr)) * tip(jf)
    return ho


def _extend_nearest(grid, mask):
    """Grid values inside the mask, and outside it the value of the nearest mask cell - so that sampling
    exactly at the outline gives the height of the body there instead of a blend with zero."""
    import cv2
    if not mask.any() or mask.all():
        return grid
    _, lab = cv2.distanceTransformWithLabels((~mask).astype(np.uint8), cv2.DIST_L2, 5,
                                             labelType=cv2.DIST_LABEL_PIXEL)
    ins = np.nonzero(mask)
    lut = np.zeros(int(lab.max()) + 1, np.int64)
    lut[lab[ins]] = np.arange(len(ins[0]))
    return np.where(mask, grid, grid[ins][lut[lab]])


def seal_lines_3d(dbg, m, fracs=PROFILE_FRACS, lift=0.01, step=0.02, ring_out=0.01, ring_below=0.01):
    """3D polylines in local coordinates (x, y, absolute z), for the Model view:
    outline   - the polygon draped on the surface;
    back      - dorsal line (mid-line at the back height);
    s10..s90  - closed cross-section rings at 10..90 % of the length ("ribs"): the oval fitted to the
                back (`lift` above it), from the ground at the outline over the back to the ground at the
                other side of the outline, and back along the ground plane (`ring_below` under it);
    Wmax      - the same ring at the widest section;
    Hmax      - vertical pin from the ground to the highest point.
    Returns [(name, (n, 3) array)]; rings are closed (last point = first point)."""
    out = []
    # outline, densified every `step`
    P = np.asarray(dbg["poly"], np.float64)
    P = np.vstack([P, P[:1]])
    pts = [P[0]]
    for p0, p1 in zip(P[:-1], P[1:]):
        k = max(1, int(math.ceil(np.hypot(*(p1 - p0)) / step)))
        for t in np.arange(1, k + 1) / float(k):
            pts.append(p0 + (p1 - p0) * t)
    pts = np.asarray(pts)
    zs = _sample(dbg["Z"], dbg, pts[:, 0], pts[:, 1])
    zg = _ground(dbg, pts[:, 0], pts[:, 1])
    zs = np.where(np.isfinite(zs), np.maximum(zs, zg), zg) + lift
    out.append(("outline", np.c_[pts, zs]))
    # back line
    Cs = dbg["Cs"]
    ov0 = dbg.get("ov")
    if ov0 is not None and ov0["ok"].sum() >= 3:        # along the tops of the ovals (as the rings)
        k = np.nonzero(ov0["ok"])[0]
        bp = Cs[k] + ov0["tp"][k][:, None] * dbg["N"][k]
        out.append(("back", np.c_[bp, _ground(dbg, bp[:, 0], bp[:, 1]) + ov0.get("Ht", ov0["H"])[k] + lift]))
    else:
        out.append(("back", np.c_[Cs, _ground(dbg, Cs[:, 0], Cs[:, 1]) + dbg["Hsm"] + lift]))

    # sections
    off, N, seg = dbg["off"], dbg["N"], dbg["seg"]
    ds = off[1] - off[0]
    edges = dbg.get("edges")
    hn = _extend_nearest(dbg["hm"], dbg["M"]).astype(np.float32)   # no drop to 0 at the outline

    def section(i):
        a_, b_ = seg[i]
        if b_ <= a_:
            return None
        if edges is not None:
            ta, tb = off[0] + edges[i][0] * ds, off[0] + edges[i][1] * ds
        else:
            ta, tb = off[a_], off[b_]
        ov = dbg.get("ov")
        if ov is not None and ov["ok"][i] and ov.get("Ht", ov["H"])[i] > 0.005:
            # oval over the back, from the outline at the ground to the top and down to the other side
            x = np.sin(np.linspace(0.0, math.pi / 2, 16))           # denser near the outline
            tp, Hi = ov["tp"][i], ov.get("Ht", ov["H"])[i]
            tl = tp - x[::-1] * (tp - ov["ta"][i])
            zl = Hi * _oval(x[::-1], ov["pl"][i])
            tr = tp + x[1:] * (ov["tb"][i] - tp)
            zr = Hi * _oval(x[1:], ov["pr"][i])
            t_top, z_top = np.r_[tl, tr], np.r_[zl, zr]
            z_top = z_top + lift * z_top / Hi                       # lift above the body, 0 at the ground
            ta, tb = t_top[0], t_top[-1]
        else:
            nt = max(3, int(math.ceil((tb - ta) / step)) + 1)
            t_top = np.linspace(ta, tb, nt)
            xy = Cs[i] + t_top[:, None] * N[i]
            z_top = np.maximum(_sample(hn, dbg, xy[:, 0], xy[:, 1], fill=0.0), 0.0) + lift
        nb = max(2, int(math.ceil((tb - ta) / step)) + 1)
        t_bot = np.linspace(tb, ta, nb)
        # up from the ground at the outline, over the back (oval), down to the ground, back along it
        t = np.r_[ta, t_top, tb, t_bot]
        h = np.r_[-ring_below, z_top, -ring_below, np.full(nb, -ring_below)]
        xy = Cs[i] + t[:, None] * N[i]
        return np.c_[xy, _ground(dbg, xy[:, 0], xy[:, 1]) + h]

    sr = dbg["s_rel"]
    fx = dbg.get("fixed_sec")
    syn = lambda i: "_syn" if fx is not None and bool(fx[i]) else ""      # synthetic (replaced) ring
    for f in fracs:
        i = int(np.argmin(np.abs(sr - f)))
        sec = section(i)
        if sec is not None and len(sec) >= 4:
            out.append(("s%d%s" % (round(f * 100), syn(i)), sec))
    sec = section(dbg["iw"])
    if sec is not None and len(sec) >= 4:
        out.append(("Wmax" + syn(dbg["iw"]), sec))
    # Hmax pin
    r, c = np.unravel_index(int(np.argmax(dbg["hm"])), dbg["hm"].shape)
    x = dbg["x0"] + (c + 0.5) * dbg["g"]; y = dbg["y1"] - (r + 0.5) * dbg["g"]
    z0 = float(_ground(dbg, x, y))
    out.append(("Hmax", np.array([[x, y, z0], [x, y, z0 + float(dbg["hm"][r, c]) + lift]])))
    return out


STATUS_RGB = {"ok": (60, 200, 60), "warn": (255, 190, 0), "bad": (230, 40, 40)}
SYNTH_RGB = (255, 140, 0)      # synthetic rings / replaced parts of the bodies


def height_rgb(h, h_top=0.40):
    """Height above ground (m) -> RGB uint8 (viridis), same scale as the QA pictures."""
    import cv2
    v = np.clip(np.asarray(h, np.float64) / h_top * 255.0, 0, 255).astype(np.uint8).reshape(-1, 1)
    return cv2.applyColorMap(v, cv2.COLORMAP_VIRIDIS).reshape(-1, 3)[:, ::-1].copy()


def seal_body_mesh(dbg, step_m=0.02):
    """Closed (watertight) triangle mesh of the seal body between the measured surface and the
    ground plane: top = the section ovals inside the outline, bottom = ground plane, (low) walls at
    the outline. Its volume equals V_round (at this resolution). Local coordinates, absolute z.
    Colours: top by height above ground (viridis 0-0.4 m), synthetic parts tinted orange, base by
    status (green/yellow/red). Returns V (n,3) float64, F (k,3) int64, RGB (n,3) uint8."""
    g = dbg["g"]
    s = max(1, int(round(step_m / g)))
    Mb, Hb, Wb = dbg["M"], (dbg["ho"] if dbg.get("ho") is not None else dbg["hm"]), dbg.get("fixw")
    r0, c0 = s // 2, s // 2
    Ms = Mb[r0::s, c0::s]
    Hg = Hb[r0::s, c0::s]
    h, w = Ms.shape
    if Ms.sum() < 3:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 3), np.uint8)
    rr, cc = np.nonzero(Ms)
    idx = -np.ones((h, w), np.int64)
    idx[rr, cc] = np.arange(len(rr))
    x = dbg["x0"] + (c0 + cc * s + 0.5) * g
    y = dbg["y1"] - (r0 + rr * s + 0.5) * g
    zg = _ground(dbg, x, y)
    zt = zg + Hg[rr, cc]
    n = len(rr)
    V = np.vstack([np.c_[x, y, zt], np.c_[x, y, zg]])
    # top triangles; quad corners: A=(r,c) B=(r,c+1) C=(r+1,c+1) D=(r+1,c); rows go south (y down)
    A = idx[:-1, :-1]; B = idx[:-1, 1:]; C = idx[1:, 1:]; D = idx[1:, :-1]
    tris = []
    full = (A >= 0) & (B >= 0) & (C >= 0) & (D >= 0)
    # counter-clockwise seen from above (x east, y north): A -> D -> C, A -> C -> B
    tris += [np.c_[A[full], D[full], C[full]], np.c_[A[full], C[full], B[full]]]
    present = (A >= 0).astype(int) + (B >= 0) + (C >= 0) + (D >= 0)
    three = present == 3
    for miss, (p, q, r_) in ((C, (A, D, B)), (A, (B, D, C)), (B, (A, D, C)), (D, (A, C, B))):  # 3 of 4 corners
        sel = three & (miss < 0)
        tris.append(np.c_[p[sel], q[sel], r_[sel]])
    T = np.vstack(tris).astype(np.int64)
    if len(T) == 0:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 3), np.uint8)
    # orientation check (normals up)
    e1 = V[T[:, 1]] - V[T[:, 0]]; e2 = V[T[:, 2]] - V[T[:, 0]]
    flip = (e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]) < 0
    T[flip] = T[flip][:, ::-1]
    bottom = T[:, ::-1] + n
    # boundary edges of the top surface (used by one triangle) -> walls
    E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    key = np.minimum(E[:, 0], E[:, 1]) * (n + 1) + np.maximum(E[:, 0], E[:, 1])
    uk, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    bnd = E[cnt[inv] == 1]
    # top has u->v and the base has (v+n)->(u+n); the wall runs v -> u -> u+n -> v+n
    u, v = bnd[:, 0], bnd[:, 1]
    walls = np.vstack([np.c_[v, u, u + n], np.c_[v, u + n, v + n]])
    # smooth outline: boundary vertices moved onto the polygon (instead of the grid staircase)
    bv = np.unique(bnd)
    P = np.asarray(dbg["poly"], np.float64)
    S0, S1 = P, np.roll(P, -1, axis=0)
    d = S1 - S0
    L2 = np.maximum((d ** 2).sum(1), 1e-12)
    q = V[bv, :2]
    t = np.clip(((q[:, None, :] - S0[None]) * d[None]).sum(2) / L2[None], 0, 1)
    proj = S0[None] + t[..., None] * d[None]
    k = np.argmin(((proj - q[:, None, :]) ** 2).sum(2), axis=1)
    new = proj[np.arange(len(bv)), k]
    hb = V[bv, 2] - V[bv + n, 2]
    zb = _ground(dbg, new[:, 0], new[:, 1])
    V[bv, :2] = new
    V[bv + n, :2] = new
    V[bv, 2] = zb + hb
    V[bv + n, 2] = zb
    F = np.vstack([T, bottom, walls])
    top = height_rgb(Hg[rr, cc]).astype(np.float64)
    if Wb is not None:                   # synthetic (replaced) parts tinted orange
        wv = 0.65 * np.asarray(Wb)[r0::s, c0::s][rr, cc][:, None]
        top = top * (1 - wv) + np.array(SYNTH_RGB, np.float64)[None] * wv
    RGB = np.vstack([np.clip(np.round(top), 0, 255).astype(np.uint8),
                     np.tile(np.array(STATUS_RGB.get(dbg.get("status"), (200, 200, 200)), np.uint8), (n, 1))])
    return V, F, RGB


def mesh_volume(V, F):
    """Signed volume of a closed mesh (positive for outward normals)."""
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    o = V.mean(0)
    return float(np.einsum("ij,ij->i", a - o, np.cross(b - o, c - o)).sum() / 6.0)


def write_ply(path, V, F, RGB=None, double=False, comment=None):
    """Binary little-endian PLY with optional vertex colours."""
    t, dt = ("double", "<f8") if double else ("float", "<f4")
    hdr = ["ply", "format binary_little_endian 1.0"]
    if comment:
        hdr += ["comment " + c for c in comment.split("\n")]
    hdr += ["element vertex %d" % len(V), "property %s x" % t, "property %s y" % t, "property %s z" % t]
    fields = [("x", dt), ("y", dt), ("z", dt)]
    if RGB is not None:
        hdr += ["property uchar red", "property uchar green", "property uchar blue"]
        fields += [("red", "u1"), ("green", "u1"), ("blue", "u1")]
    hdr += ["element face %d" % len(F), "property list uchar int vertex_indices", "end_header"]
    vr = np.zeros(len(V), dtype=fields)
    vr["x"], vr["y"], vr["z"] = V[:, 0], V[:, 1], V[:, 2]
    if RGB is not None:
        vr["red"], vr["green"], vr["blue"] = RGB[:, 0], RGB[:, 1], RGB[:, 2]
    fr = np.zeros(len(F), dtype=[("n", "u1"), ("i", "<i4", (3,))])
    fr["n"] = 3
    fr["i"] = F
    with open(path, "wb") as f:
        f.write(("\n".join(hdr) + "\n").encode("ascii"))
        vr.tofile(f)
        fr.tofile(f)
