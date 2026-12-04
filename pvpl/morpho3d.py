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
}

PROFILE_FRACS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)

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
              "ring_valid_frac", "frac_below_ground", "mesh_cover_frac", "mesh_edge_med_m", "n_touching", "min_gap_m"])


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
def measure_seal(poly, others, surface, params=None):
    """poly: (N,2) seal outline, local meters; others: list of neighbour outlines;
    surface(x0, y1, w, h, g) -> height grid (NaN = no data).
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
    Hs = cv2.remap(hm.astype(np.float32), mapx, mapy, cv2.INTER_LINEAR, borderValue=0)
    c0 = int(np.argmin(np.abs(off)))
    Wk, Hk, Ak, Dk = np.zeros(ns), np.zeros(ns), np.zeros(ns), np.zeros(ns)
    seg_ends = np.zeros((ns, 2), int)
    edges = np.zeros((ns, 2))           # sub-sample edge positions (in sample indices)
    for i in range(ns):
        r = _runs_containing(Ms[i], c0)
        if r is None:
            continue
        a_, b_ = r
        seg_ends[i] = (a_, b_)
        hh = Hs[i, a_:b_ + 1]
        # sub-sample edges: where the interpolated mask crosses 0.5
        fa = Mf[i, a_ - 1] if a_ > 0 else 0.0
        fb = Mf[i, b_ + 1] if b_ + 1 < Mf.shape[1] else 0.0
        ea = a_ - (Mf[i, a_] - 0.5) / max(Mf[i, a_] - fa, 1e-6)
        eb = b_ + (Mf[i, b_] - 0.5) / max(Mf[i, b_] - fb, 1e-6)
        Wk[i] = max(eb - ea, 1.0) * ds
        edges[i] = (ea, eb)
        Hk[i] = float(hh.max())
        Ak[i] = float(hh.sum() * ds)
        Dk[i] = float(np.sum(np.sqrt(ds * ds + np.diff(np.r_[0.0, hh, 0.0]) ** 2)))
    if ns >= 5:  # 3-point smoothing of widths: removes the upward bias of max() from pixel quantization
        Wk = np.convolve(np.r_[Wk[0], Wk, Wk[-1]], np.ones(3) / 3.0, mode="valid")
    s_rel = sa / max(sa[-1], 1e-9)
    dsa = np.gradient(sa) if ns > 1 else np.array([st])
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
             "section_area_m2": float(Ak[i])} for i in range(ns)]
    dbg = {"hm": hm, "M": M, "x0": x0, "y1": y1, "g": g, "Cs": Cs, "N": N, "off": off,
           "iw": iw, "seg_w": seg_ends[iw], "O": O, "coef": (float(a), float(b), float(c)), "Z": Z,
           "Hs": Hs, "seg": seg_ends, "edges": edges, "Hsm": Hsm, "s_rel": s_rel, "poly": poly, "status": m["status"]}
    return m, prof, dbg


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


def seal_lines_3d(dbg, m, fracs=PROFILE_FRACS, lift=0.01, step=0.02, ring_out=0.01, ring_below=0.01):
    """3D polylines in local coordinates (x, y, absolute z), for the Model view:
    outline   - the polygon draped on the surface;
    back      - dorsal line (mid-line at the back height);
    s10..s90  - closed cross-section rings at 10..90 % of the length ("ribs"): over the back
                (surface profile, `lift` above it), down both sides at the body edges (`ring_out`
                outside), and back along the ground plane (`ring_below` under it) - the outline of
                the measured section area;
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
    out.append(("back", np.c_[Cs, _ground(dbg, Cs[:, 0], Cs[:, 1]) + dbg["Hsm"] + lift]))

    # sections
    off, N, Hs, seg = dbg["off"], dbg["N"], dbg["Hs"], dbg["seg"]
    ds = off[1] - off[0]
    every = max(1, int(round(step / ds)))

    edges = dbg.get("edges")

    def section(i):
        a_, b_ = seg[i]
        if b_ <= a_:
            return None
        idx = np.unique(np.r_[np.arange(a_, b_ + 1, every), b_])
        # top: the surface profile over the back
        t_top = off[idx]
        h_top = Hs[i, idx] + lift
        # exact body edges (sub-sample), pushed `ring_out` outwards
        if edges is not None:
            ta = off[0] + edges[i][0] * ds
            tb = off[0] + edges[i][1] * ds
        else:
            ta, tb = off[a_], off[b_]
        ta, tb = min(ta, t_top[0]) - ring_out, max(tb, t_top[-1]) + ring_out
        # bottom: along the ground, from the right edge back to the left one
        nb = max(2, int(math.ceil((tb - ta) / step)) + 1)
        t_bot = np.linspace(tb, ta, nb)
        t = np.r_[ta, t_top, tb, t_bot, ta]                               # closed ring
        h = np.r_[h_top[0], h_top, h_top[-1], np.full(nb, -ring_below), h_top[0]]
        xy = Cs[i] + t[:, None] * N[i]
        return np.c_[xy, _ground(dbg, xy[:, 0], xy[:, 1]) + h]

    sr = dbg["s_rel"]
    for f in fracs:
        sec = section(int(np.argmin(np.abs(sr - f))))
        if sec is not None and len(sec) >= 4:
            out.append(("s%d" % round(f * 100), sec))
    sec = section(dbg["iw"])
    if sec is not None and len(sec) >= 4:
        out.append(("Wmax", sec))
    # Hmax pin
    r, c = np.unravel_index(int(np.argmax(dbg["hm"])), dbg["hm"].shape)
    x = dbg["x0"] + (c + 0.5) * dbg["g"]; y = dbg["y1"] - (r + 0.5) * dbg["g"]
    z0 = float(_ground(dbg, x, y))
    out.append(("Hmax", np.array([[x, y, z0], [x, y, z0 + float(dbg["hm"][r, c]) + lift]])))
    return out


STATUS_RGB = {"ok": (60, 200, 60), "warn": (255, 190, 0), "bad": (230, 40, 40)}


def height_rgb(h, h_top=0.40):
    """Height above ground (m) -> RGB uint8 (viridis), same scale as the QA pictures."""
    import cv2
    v = np.clip(np.asarray(h, np.float64) / h_top * 255.0, 0, 255).astype(np.uint8).reshape(-1, 1)
    return cv2.applyColorMap(v, cv2.COLORMAP_VIRIDIS).reshape(-1, 3)[:, ::-1].copy()


def seal_body_mesh(dbg, step_m=0.02):
    """Closed (watertight) triangle mesh of the seal body between the measured surface and the
    ground plane: top = height field inside the mask, bottom = ground plane, vertical walls.
    Its volume equals V_hf (at this resolution). Local coordinates, absolute z.
    Colours: top by height above ground (viridis 0-0.4 m), base by status (green/yellow/red).
    Returns V (n,3) float64, F (k,3) int64, RGB (n,3) uint8."""
    g = dbg["g"]
    s = max(1, int(round(step_m / g)))
    hm, M = dbg["hm"], dbg["M"]
    r0, c0 = s // 2, s // 2
    Ms = M[r0::s, c0::s]
    Hg = hm[r0::s, c0::s]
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
    RGB = np.vstack([height_rgb(Hg[rr, cc]),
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
