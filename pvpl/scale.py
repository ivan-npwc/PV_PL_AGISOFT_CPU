# -*- coding: utf-8 -*-
"""
Scale transfer between two orthomosaics of one site through fixed ground features (rocks).

k = length on the orthomosaic / true length. A flight with rods of known length gives k of its own
orthomosaic. Another flight of the same site gets k through the ground itself: the same rocks are found on
both orthomosaics, the ratio of the distances between them (other flight / flight with rods) is the scale
of the pair, and k of the other flight = k of the flight with rods x scale.

No Metashape here: pictures and height grids come in as arrays. Positions are metres of one map projection
(x east, y north); control points for the check page are metres from the top left corner of each picture.

  picture_features, relief_features   SIFT features of the picture of the surface and of the relief
  match            control points of two orthomosaics: the main part of the site and the parts that lie
                   differently on the two (rocks tied to each other by drone coordinates only)
  pick             a few of them spread evenly over the site: the first points a person checks
  fit              similarity transform of control points: scale, its standard error, misfit of every point
  rods_k           k from rods of known length
  rods_spread, judge   do the rods agree, and can the lengths of a flight with this k be used for sizes
  rods_per_part, part_with_rods   the part of the site where the rods lay: the scale goes through it
  write_pyramid, shaded_relief, overlap_gap, write_data_js   picture tiles and data of the check page
"""
import json
import math
import os

import cv2
import numpy as np

TILE = 512                    # tile of the check page, pixels
FILL = 40                     # grey of the places without a picture
SIFT_TILE = 2048              # features are searched tile by tile
R_NEAR = 12.0                 # first matches: the same rock lies within this distance by the map coordinates, m
R_GUIDED = (0.35, 0.5, 0.5)   # second pass: radius around the predicted place, per kind of feature, m
R_FAR = 3.0                   # ... and the ring in which no other feature may look the same, m
MAX_FEATURES = 40000          # per kind of feature and orthomosaic, inside the common area
MAX_PARTS = 4                 # parts of a site that lie differently on the two orthomosaics: no more than this
PART_MIN = (40, 6)            # a part besides the main one: at least this many control points and 5-m cells
KINDS = ("picture", "local relief", "shaded relief")     # kind 0, 1, 2 of a control point

# Limits of the judgement, per cent. They were set on 48 orthomosaics of harbour seal haul-outs, 23 of them with rods.
MAX_ERROR = 5.0               # sizes are used when the scale is wrong by no more than this: the check itself is exact to 1-3 %
MAX_ROD_SPREAD = 3.0          # a flight with rods is a good reference when its rods agree within this
MAX_SE = 3.5                  # a scale carried over with a larger standard error decides nothing


# =====================================================================
#                               features
# =====================================================================
def _starts(n, tile, step):
    out = [0]
    while out[-1] + tile < n:
        out.append(out[-1] + step)
    return out


def _tiled_sift(img, mask, sift, ov, min_cover, prep=None, step=None):
    """SIFT tile by tile; tiles overlap by `ov` pixels and every place belongs to one tile.
    Returns pixel positions (centre of the first pixel = 0), feature sizes in pixels, descriptors."""
    H, W = img.shape[:2]
    ys, xs = _starts(H, SIFT_TILE, SIFT_TILE - ov), _starts(W, SIFT_TILE, SIFT_TILE - ov)
    XY, SZ, DS, n = [], [], [], 0
    for y0 in ys:
        for x0 in xs:
            n += 1
            if step is not None:
                step(n / float(len(ys) * len(xs)))
            m = mask[y0:y0 + SIFT_TILE, x0:x0 + SIFT_TILE]
            if m.size == 0 or (m > 0).mean() < min_cover:
                continue
            t = img[y0:y0 + SIFT_TILE, x0:x0 + SIFT_TILE]
            kp, ds = sift.detectAndCompute(prep(t) if prep is not None else t, m)
            if ds is None or not len(kp):
                continue
            q = np.array([k.pt for k in kp], np.float64) + (x0, y0)
            keep = np.ones(len(q), bool)
            if x0 > 0:
                keep &= q[:, 0] >= x0 + ov / 2.0
            if x0 + SIFT_TILE < W:
                keep &= q[:, 0] < x0 + SIFT_TILE - ov / 2.0
            if y0 > 0:
                keep &= q[:, 1] >= y0 + ov / 2.0
            if y0 + SIFT_TILE < H:
                keep &= q[:, 1] < y0 + SIFT_TILE - ov / 2.0
            XY.append(q[keep])
            SZ.append(np.array([k.size for k in kp], np.float64)[keep])
            DS.append(ds[keep])
    if not XY:
        return np.zeros((0, 2)), np.zeros(0), np.zeros((0, 128), np.uint8)
    return np.concatenate(XY), np.concatenate(SZ), np.clip(np.rint(np.concatenate(DS)), 0, 255).astype(np.uint8)


def picture_features(gray, mask, res, x0, y1, step=None):
    """Features of the picture of the surface. gray: uint8 (H, W); mask: > 0 where there is a picture;
    res: pixel size, m; x0, y1: outer corner of the top left pixel. Returns (xy in metres, descriptors)."""
    alpha = cv2.erode((mask > 0).astype(np.uint8) * 255, np.ones((9, 9), np.uint8))
    sift = cv2.SIFT_create(nfeatures=2500, contrastThreshold=0.03)
    clahe = cv2.createCLAHE(2.0, (8, 8))
    q, _, ds = _tiled_sift(gray, alpha, sift, 96, 0.03, clahe.apply, step)
    return np.c_[x0 + (q[:, 0] + 0.5) * res, y1 - (q[:, 1] + 0.5) * res], ds


def _filled(z):
    """Heights (0 where there is none) with pinholes filled from their neighbours, and the mask."""
    m = np.isfinite(z).astype(np.float32)
    z0 = np.where(m > 0, z, 0).astype(np.float32)
    k = np.ones((3, 3), np.float32)
    for _ in range(3):
        s, c = cv2.filter2D(z0, -1, k), cv2.filter2D(m, -1, k)
        hole = (m == 0) & (c >= 3)
        z0[hole] = s[hole] / c[hole]
        m[hole] = 1
    return z0, m


def relief_pictures(z, res):
    """Two pictures of a height grid for the features: local relief (height minus its smoothed copy,
    +-20 cm over the grey range) and shaded relief; and the mask of the cells well inside the grid."""
    z0, m = _filled(z)
    sg = 0.6 / res
    smooth = cv2.GaussianBlur(z0 * m, (0, 0), sg) / np.maximum(cv2.GaussianBlur(m, (0, 0), sg), 1e-3)
    local = np.clip(127 + (z0 - smooth) * (127 / 0.20), 0, 255).astype(np.uint8)
    del smooth
    zs = cv2.GaussianBlur(z0, (0, 0), max(0.5, 0.05 / res))
    gy, gx = np.gradient(zs, res)
    shaded = np.clip(127 + 160 * (gx - gy) / math.sqrt(2) / np.sqrt(1 + gx ** 2 + gy ** 2), 0, 255).astype(np.uint8)
    ok = cv2.erode((m > 0).astype(np.uint8) * 255, np.ones((int(0.6 / res) | 1,) * 2, np.uint8))
    return local, shaded, ok


def relief_features(z, res, x0, y1, step=None):
    """Features of the shape of the ground. z: height grid (NaN where there is none) with cells of `res`
    metres; x0, y1: outer corner of its top left cell. Returns [(xy, descriptors) of the local relief,
    (xy, descriptors) of the shaded relief]. They hold when algae and grass change between years."""
    local, shaded, ok = relief_pictures(z, res)
    sift = cv2.SIFT_create(nfeatures=6000, contrastThreshold=0.02, edgeThreshold=12)
    out = []
    for i, im in enumerate((local, shaded)):
        q, sz, ds = _tiled_sift(im, ok, sift, 128, 0.02, None,
                                (lambda f, i=i: step((i + f) / 2.0)) if step is not None else None)
        keep = sz * res >= 0.25
        out.append((np.c_[x0 + (q[keep, 0] + 0.5) * res, y1 - (q[keep, 1] + 0.5) * res], ds[keep]))
    return out


# =====================================================================
#                      similarity transform, fit
# =====================================================================
def umeyama(P, Q):
    """Similarity transform Q ~ s * R @ P + t by least squares. Returns s, R (2 x 2), t."""
    mp, mq = P.mean(0), Q.mean(0)
    p, q = P - mp, Q - mq
    u, s, vt = np.linalg.svd(p.T @ q)
    d = np.diag([1.0, np.sign(np.linalg.det(vt.T @ u.T))])
    R = vt.T @ d @ u.T
    sc = (s * np.diag(d)).sum() / (p ** 2).sum()
    return sc, R, mq - sc * mp @ R.T


def fit(P, Q):
    """Similarity transform of control points, Q = a * P + t in complex numbers (both in metres).
    scale = distance on Q / distance on P; se: standard error of the scale from the misfit of the points
    (None with fewer than 3 points); misfit: metres, per point. None with fewer than 2 points."""
    P = np.asarray(P, np.float64).reshape(-1, 2)
    Q = np.asarray(Q, np.float64).reshape(-1, 2)
    n = len(P)
    if n < 2:
        return None
    zp, zq = P[:, 0] + 1j * P[:, 1], Q[:, 0] + 1j * Q[:, 1]
    mp, mq = zp.mean(), zq.mean()
    sp = float((abs(zp - mp) ** 2).sum())
    if sp < 1e-6:
        return None
    a = (np.conj(zp - mp) * (zq - mq)).sum() / sp
    t = mq - a * mp
    r = abs(a * zp + t - zq)
    ss = float((r ** 2).sum())
    return {"a": [float(a.real), float(a.imag)], "t": [float(t.real), float(t.imag)], "scale": float(abs(a)),
            "turn_deg": float(np.degrees(np.angle(a))), "n": int(n), "misfit": r, "rms": math.sqrt(ss / n),
            "se": math.sqrt(ss / (2 * n - 4) / sp) if n >= 3 else None}


def rods_k(measured, true):
    """k of an orthomosaic from rods: median of (length on the orthomosaic / true length)."""
    r = np.asarray(measured, np.float64) / np.asarray(true, np.float64)
    return {"k": float(np.median(r)), "n": int(len(r)), "sd": float(r.std(ddof=1)) if len(r) > 1 else None}


def rods_spread(k, sd):
    """How far the rods of a flight disagree, per cent: standard deviation of (length on the orthomosaic /
    true length) against its median. None when it is not known."""
    return 100.0 * float(sd) / float(k) if sd is not None and k else None


def judge(k, spread=None, se=None):
    """Can the lengths of a flight with this k be used for sizes?
    spread: disagreement of the rods k comes from, per cent; se: standard error of the scale carried over
    through the rocks, per cent. Returns {"error": per cent, above 0 when lengths are too long, "ok": True,
    False or None, "why"}; ok is None when k itself cannot decide: the rods disagree ("rods") or the scale
    is carried over too roughly ("points")."""
    error = (float(k) - 1.0) * 100.0
    if spread is not None and spread > MAX_ROD_SPREAD:
        return {"error": error, "ok": None, "why": "rods"}
    if se is not None and se > MAX_SE:
        return {"error": error, "ok": None, "why": "points"}
    return {"error": error, "ok": abs(error) <= MAX_ERROR, "why": None}


def length_words(k):
    """'true', '0.6% too long' or '4.6% too short'."""
    d = (float(k) - 1.0) * 100.0
    return "true" if abs(d) < 0.05 else "%.1f%% too %s" % (abs(d), "long" if d > 0 else "short")


def rods_per_part(parts, rods, near=10.0):
    """How many rods lie on every part of a site. parts: positions of the control points of each part;
    rods: middles of the rods, in the same coordinates (metres). A rod belongs to the part whose control
    point is the nearest to it, when that point is within `near` metres; otherwise to no part."""
    counts = [0] * len(parts)
    rods = np.asarray(rods, np.float64).reshape(-1, 2)
    if not len(rods) or not len(parts):
        return counts
    d = np.array([[np.sqrt(((np.asarray(P, np.float64).reshape(-1, 2) - r) ** 2).sum(1)).min() if len(P)
                   else np.inf for r in rods] for P in parts])
    for j, i in enumerate(d.argmin(0)):
        if d[i, j] <= near:
            counts[int(i)] += 1
    return counts


def part_with_rods(counts):
    """The part of a site through which the scale is transferred. k of the reference flight was measured
    where its rods lay, so it is the first part (they come from the largest one) that holds at least a
    third of the rods; the first one when the places of the rods are not known."""
    total = sum(counts)
    if not total:
        return 0
    for i, c in enumerate(counts):
        if 3 * c >= total:
            return i
    return int(np.argmax(counts))


# =====================================================================
#                               matching
# =====================================================================
def _best_in_radius(pa, da, da2, xb, db, db2, r, ratio, r_far=None):
    """For every feature of A (pa: its expected place among the features of B) the feature of B with the
    nearest descriptor within r metres. It is taken when it is clearly better (ratio) than the second best
    within r, or - with r_far - than every feature in the ring r..r_far. Returns the index in B, or -1.
    The site is cut into square blocks; every block is one matrix of descriptor distances."""
    out = np.full(len(pa), -1, np.int64)
    if not len(pa) or not len(xb):
        return out
    big = float(r_far or r)
    S = max(2.0 * big, 6.0)
    o = np.minimum(pa.min(0), xb.min(0))
    ca, cb = np.floor((pa - o) / S).astype(np.int64), np.floor((xb - o) / S).astype(np.int64)
    nx = int(max(ca[:, 0].max(), cb[:, 0].max())) + 3
    ka, kb = (ca[:, 1] + 1) * nx + ca[:, 0] + 1, (cb[:, 1] + 1) * nx + cb[:, 0] + 1
    oa, ob = np.argsort(ka, kind="stable"), np.argsort(kb, kind="stable")
    kas, kbs = ka[oa], kb[ob]
    keys, first = np.unique(kas, return_index=True)
    last = np.r_[first[1:], len(kas)]
    pa32, xb32 = (pa - o).astype(np.float32), (xb - o).astype(np.float32)
    r2, far2, rr = np.float32(r * r), np.float32(big * big), np.float32(ratio * ratio)
    for key, s0, e0 in zip(keys, first, last):
        ia = oa[s0:e0]
        parts = []
        for dy in (-1, 0, 1):                       # the 3 x 3 blocks around: three runs of neighbouring keys
            lo = np.searchsorted(kbs, key + dy * nx - 1, "left")
            hi = np.searchsorted(kbs, key + dy * nx + 1, "right")
            if hi > lo:
                parts.append(ob[lo:hi])
        if not parts:
            continue
        ib = np.concatenate(parts)
        dx = pa32[ia, 0][:, None] - xb32[ib, 0][None, :]
        dy_ = pa32[ia, 1][:, None] - xb32[ib, 1][None, :]
        d2 = dx * dx + dy_ * dy_
        near = d2 <= r2
        if not near.any():
            continue
        D = da2[ia][:, None] + db2[ib][None, :] - 2.0 * (da[ia] @ db[ib].T)      # squared descriptor distance
        Dn = np.where(near, D, np.inf)
        rows = np.arange(len(ia))
        j = Dn.argmin(1)
        d1 = Dn[rows, j]
        if r_far:
            other = np.where((d2 > r2) & (d2 <= far2), D, np.inf).min(1)
            ok = np.isfinite(d1) & (d1 < rr * other)
        else:
            cnt = near.sum(1)
            Dn[rows, j] = np.inf
            ok = (cnt >= 2) & (d1 < rr * Dn.min(1))
        out[ia[ok]] = ib[j[ok]]
    return out


def _mutual(Fa, Fb, r, ratio, T=None, r_far=None):
    """Pairs of features that choose each other. T: transform A -> B (scale, R, t) for the expected places."""
    xa, da, da2 = Fa
    xb, db, db2 = Fb
    if not len(xa) or not len(xb):
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    if T is None:
        pa, pb = xa, xb
    else:
        sc, R, t = T
        pa, pb = xa @ R.T * sc + t, (xb - t) @ R / sc
    ab = _best_in_radius(pa, da, da2, xb, db, db2, r, ratio, r_far)
    ba = _best_in_radius(pb, db, db2, xa, da, da2, r, ratio, r_far)
    i = np.where(ab >= 0)[0]
    i = i[ba[ab[i]] == i]
    return i, ab[i]


def _knn_pairs(matcher, da, db):
    out = {}
    for mm in matcher.knnMatch(da, db, k=2):
        if len(mm) == 2 and mm[0].distance < 0.8 * mm[1].distance:
            out[mm[0].queryIdx] = mm[0].trainIdx
    return out


def _anywhere(da, db):
    """Mutual best matches by the descriptor alone, wherever the features lie (no map coordinates used)."""
    if len(da) < 3 or len(db) < 3:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    try:
        m = cv2.FlannBasedMatcher(dict(algorithm=1, trees=8), dict(checks=96))
        ab, ba = _knn_pairs(m, da, db), _knn_pairs(m, db, da)
    except Exception:
        m = cv2.BFMatcher(cv2.NORM_L2)
        ab, ba = _knn_pairs(m, da, db), _knn_pairs(m, db, da)
    mm = [(p, q) for p, q in ab.items() if ba.get(q) == p]
    return np.array([p for p, _ in mm], np.int64), np.array([q for _, q in mm], np.int64)


def _ransac(P, Q):
    if len(P) < 8:
        return None
    T, inl = cv2.estimateAffinePartial2D(P.astype(np.float32), Q.astype(np.float32), method=cv2.RANSAC,
                                         ransacReprojThreshold=0.3, maxIters=300000, confidence=0.9999,
                                         refineIters=0)
    if T is None or inl is None or inl.sum() < 8:
        return None
    return inl.ravel().astype(bool)


def _refit(P, Q, ok, floor=0.03):
    """Least-squares similarity with the far points dropped step by step (3 x median misfit, not below `floor`)."""
    for _ in range(10):
        sc, R, t = umeyama(P[ok], Q[ok])
        e = np.linalg.norm(P @ R.T * sc + t - Q, axis=1)
        new = e < max(3 * np.median(e[ok]), floor)
        if (new == ok).all() or new.sum() < 12:
            break
        ok = new
    sc, R, t = umeyama(P[ok], Q[ok])
    return sc, R, t, np.linalg.norm(P @ R.T * sc + t - Q, axis=1), ok


def _guided(A, B, T):
    P, Q, C = [], [], []
    for c in range(3):
        i, j = _mutual(A[c], B[c], R_GUIDED[c], 0.9, T, R_FAR)
        P.append(A[c][0][i])
        Q.append(B[c][0][j])
        C.append(np.full(len(i), c, np.int8))
    return np.concatenate(P), np.concatenate(Q), np.concatenate(C)


def _cells(X, size=5.0):
    """Number of size-metre cells of the ground that hold at least one point."""
    return int(len(np.unique(np.floor(np.asarray(X) / size).astype(np.int64), axis=0))) if len(X) else 0


def _thin(P, rng, size=5.0, keep=2):
    """Indices of at most `keep` points per size-metre cell, taken at random."""
    order = rng.permutation(len(P))
    inv = np.unique(np.floor(P[order] / size).astype(np.int64), axis=0, return_inverse=True)[1].ravel()
    srt = np.argsort(inv, kind="stable")
    start = np.r_[0, np.where(np.diff(inv[srt]))[0] + 1]
    rank = np.empty(len(P), np.int64)
    rank[srt] = np.arange(len(srt)) - np.repeat(start, np.diff(np.r_[start, len(srt)]))
    return np.sort(order[rank < keep])


def _first_transforms(P, Q, rng):
    """Similarity transforms the first matches agree on. Rocks of one site that are separated by water can
    lie a little differently on the two orthomosaics (each is tied to the others by drone coordinates only),
    so there may be more than one: the transform most matches agree on; the one found when every 5-m cell
    of the ground has no more than two votes - a rock dense with features cannot outvote the rest; and the
    one the matches left over agree on."""
    out = []

    def add(ok):
        if ok is None or ok.sum() < 12:
            return
        sc, R, t, e, ok = _refit(P, Q, ok)
        new = P @ R.T * sc + t
        if all(np.median(np.linalg.norm(new - (P @ R2.T * s2 + t2), axis=1)) > 0.3 for s2, R2, t2 in out):
            out.append((sc, R, t))

    add(_ransac(P, Q))
    i = _thin(P, rng)
    if 12 <= len(i) < 0.8 * len(P):
        ok = _ransac(P[i], Q[i])
        if ok is not None and ok.sum() >= 8:
            sc, R, t = umeyama(P[i][ok], Q[i][ok])
            add(np.linalg.norm(P @ R.T * sc + t - Q, axis=1) < 0.3)
    for _ in range(MAX_PARTS - 1 if out else 0):
        left = np.ones(len(P), bool)
        for sc, R, t in out:
            left &= np.linalg.norm(P @ R.T * sc + t - Q, axis=1) > 1.0
        ok = _ransac(P[left], Q[left]) if left.sum() >= 12 else None
        if ok is None or ok.sum() < 12:
            break
        n = len(out)
        i = np.where(left)[0][ok]
        sc, R, t = umeyama(P[i], Q[i])
        add(np.linalg.norm(P @ R.T * sc + t - Q, axis=1) < 0.3)
        if len(out) == n:
            break
    return out


def match(A, B, geo=True, step=None):
    """Control points of two orthomosaics of one site.

    A, B: three (xy, descriptors) pairs each - features of the picture, of the local relief and of the
    shaded relief (an empty pair where there is none). geo: both are in the same map coordinates.

    1) first matches: the best feature within R_NEAR of the same map place (or, when that gives nothing or
       there are no common map coordinates, by the descriptor alone); similarity transforms by RANSAC;
    2) every feature is matched again within a small radius of its predicted place, twice more; the
       transform whose matches cover the most ground gives the main part of the site;
    3) the same search with the transform shifted by 5 m counts what chance alone gives (decoy).

    Returns {"P", "Q": positions on A and on B, "kind", "scale", "turn_deg", "rms_cm", "n", "cells", ...}
    or {"error": text}; scale = distance on B / distance on A. "parts": the other parts of the site -
    rocks that lie differently on the two orthomosaics - each with its own "P", "Q", "kind", "scale",
    "turn_deg", "n", "cells" and "apart_m" (how far the main transform would put its points)."""
    rng = np.random.default_rng(1)
    say = step or (lambda f: None)
    A = [(np.asarray(xy, np.float64).reshape(-1, 2), np.asarray(ds)) for xy, ds in A]
    B = [(np.asarray(xy, np.float64).reshape(-1, 2), np.asarray(ds)) for xy, ds in B]
    while len(A) < 3:
        A.append((np.zeros((0, 2)), np.zeros((0, 128), np.uint8)))
    while len(B) < 3:
        B.append((np.zeros((0, 2)), np.zeros((0, 128), np.uint8)))
    allA, allB = np.concatenate([f[0] for f in A]), np.concatenate([f[0] for f in B])
    if len(allA) < 50 or len(allB) < 50:
        return {"error": "too few features"}
    lo = hi = None
    if geo:
        lo, hi = np.maximum(allA.min(0), allB.min(0)) - R_NEAR, np.minimum(allA.max(0), allB.max(0)) + R_NEAR
        if (hi - lo).min() < 2 * R_NEAR + 5:
            return {"error": "no overlap"}
        ca = cb = (lo + hi) / 2.0
    else:
        ca, cb = allA.mean(0), allB.mean(0)

    def cut(F, c):
        out = []
        for xy, ds in F:
            i = np.where(((xy >= lo) & (xy <= hi)).all(1))[0] if geo else np.arange(len(xy))
            if len(i) > MAX_FEATURES:
                i = np.sort(rng.choice(i, MAX_FEATURES, replace=False))
            d = np.ascontiguousarray(ds[i], np.float32)
            out.append((xy[i] - c, d, (d * d).sum(1)))
        return out

    A, B = cut(A, ca), cut(B, cb)
    r = {"features": [[len(A[c][0]), len(B[c][0])] for c in range(3)]}
    if min(len(A[0][0]), len(B[0][0])) < 200 and min(len(A[1][0]), len(B[1][0])) < 100:
        return dict(r, error="no overlap" if geo else "too few features")
    found = []
    stages = ("near", "anywhere") if geo else ("anywhere",)
    for n, stage in enumerate(stages):
        say(0.05 + 0.45 * n / len(stages))
        if stage == "near":
            m = [_mutual(A[c], B[c], R_NEAR, 0.8) for c in range(3)]
        else:
            m = [_anywhere(A[c][1], B[c][1]) for c in range(3)]
        P = np.concatenate([A[c][0][m[c][0]] for c in range(3)])
        Q = np.concatenate([B[c][0][m[c][1]] for c in range(3)])
        r["first_" + stage] = [len(m[c][0]) for c in range(3)]
        for cand in (_first_transforms(P, Q, rng) if len(P) >= 12 else []):
            g = _guided(A, B, cand)
            if len(g[0]) < 25:
                continue
            sc, R, t, e, ok = _refit(g[0], g[1], np.ones(len(g[0]), bool))
            found.append(((_cells(g[0][ok]), int(ok.sum())), (sc, R, t), g))
        if found:
            r["stage"] = stage
            break
    if not found:
        return dict(r, error="no transform")
    found.sort(key=lambda f: f[0], reverse=True)                  # the most ground covered, then the most matches

    def solve(T, first):
        """Two more rounds of matching around a transform: control points of the part, or None."""
        for n in range(2):
            P, Q, C = first if n == 0 else _guided(A, B, T)
            if len(P) < 20:
                return None
            sc, R, t, e, ok = _refit(P, Q, np.ones(len(P), bool))
            T = (sc, R, t)
        return P[ok], Q[ok], C[ok]

    def numbers(Pi, Qi, Ci):
        """Scale and its numbers by the control points of one part."""
        sc, R, t = umeyama(Pi, Qi)
        e = np.linalg.norm(Pi @ R.T * sc + t - Qi, axis=1)
        ev = np.sqrt(np.maximum(np.linalg.eigvalsh(np.cov(Pi.T)), 0))
        cid = np.unique(np.floor(Pi / 5.0).astype(np.int64), axis=0, return_inverse=True)[1].ravel()
        nc = int(cid.max()) + 1                                                   # standard error: 5-m cells resampled
        idx = [np.where(cid == c)[0] for c in range(nc)]
        bs = []
        for _ in range(300 if nc >= 4 else 0):
            k = np.concatenate([idx[c] for c in rng.integers(0, nc, nc)])
            bs.append(umeyama(Pi[k], Qi[k])[0])
        return (sc, R, t), dict(P=Pi + ca, Q=Qi + cb, kind=Ci, scale=float(sc),
                                turn_deg=float(np.degrees(np.arctan2(R[1, 0], R[0, 0]))),
                                rms_cm=float(100 * np.sqrt((e ** 2).mean())), n=int(len(Pi)),
                                n_picture=int((Ci == 0).sum()), n_relief=int((Ci > 0).sum()), cells=nc,
                                se_scale=float(np.std(bs)) if bs else None,
                                spread_m=[float(ev[1]), float(ev[0])])

    say(0.55)
    main = solve(found[0][1], found[0][2])
    if main is None:
        return dict(r, error="few matches")
    Pi, Qi, Ci = main
    (sc, R, t), out = numbers(Pi, Qi, Ci)
    say(0.75)
    Pd, Qd, _ = _guided(A, B, (sc, R, t + np.array([5.0, 0.0]) @ R.T))            # decoy: transform shifted by 5 m
    decoy = int(_refit(Pd, Qd, np.ones(len(Pd), bool))[4].sum()) if len(Pd) >= 12 else 0

    def kind_scale(w):                                                            # scale from one kind of feature
        if w.sum() < 30 or math.sqrt(max(np.linalg.eigvalsh(np.cov(Pi[w].T))[0], 0)) < 2:
            return None
        return float(umeyama(Pi[w], Qi[w])[0])

    out.update(decoy=decoy, scale_picture=kind_scale(Ci == 0), scale_relief=kind_scale(Ci > 0))
    # other parts of the site: rocks that lie differently on the two orthomosaics, each with its own points
    parts, taken = [], {p.tobytes() for p in np.round(Pi, 3)}
    for n, (_, T2, g2) in enumerate(found[1:MAX_PARTS]):
        say(0.8 + 0.05 * n)
        got = solve(T2, g2)
        if got is None:
            continue
        keep = np.array([p.tobytes() not in taken for p in np.round(got[0], 3)], bool)
        P2, Q2, C2 = got[0][keep], got[1][keep], got[2][keep]
        if len(P2) < PART_MIN[0] or _cells(P2) < PART_MIN[1]:
            continue
        (s2, R2, t2), d = numbers(P2, Q2, C2)
        apart = float(np.median(np.linalg.norm(P2 @ R.T * sc + t - (P2 @ R2.T * s2 + t2), axis=1)))
        if apart <= 0.5:                                          # the same placing found twice
            continue
        parts.append(dict(d, apart_m=apart))
        taken |= {p.tobytes() for p in np.round(P2, 3)}
    say(1.0)
    return dict(r, parts=parts, **out)


def pick(X, kind, n):
    """n control points spread evenly over the site: a grid along the principal axes of the points, in every
    cell the point nearest to its centre. A point found on the picture is taken before a point found on the
    relief: it is easier to check by eye. Returns indices in walking order (neighbours follow each other)."""
    X = np.asarray(X, np.float64)
    kind = np.asarray(kind)
    if len(X) <= n:
        return list(range(len(X)))
    c = X.mean(0)
    _, _, vt = np.linalg.svd(X - c, full_matrices=False)
    Y = (X - c) @ vt.T
    lo, hi = np.percentile(Y, 1, axis=0), np.percentile(Y, 99, axis=0)
    ext = np.maximum(hi - lo, 1e-6)
    ny = int(np.clip(round(math.sqrt(n * ext[1] / ext[0])), 1, n))
    nx = int(math.ceil(n / float(ny)))
    size = ext / (nx, ny)
    ch = []
    for i in range(nx):
        for j in (range(ny) if i % 2 == 0 else range(ny - 1, -1, -1)):
            cc = lo + (np.array([i, j]) + 0.5) * size
            w = np.where((np.abs(Y - cc) <= size / 2).all(1))[0]
            if not len(w):
                continue
            t = w[kind[w] == 0]
            if len(t) and np.linalg.norm(Y[t] - cc, axis=1).min() <= 0.7 * np.linalg.norm(size) / 2:
                w = t
            ch.append(int(w[np.linalg.norm(Y[w] - cc, axis=1).argmin()]))
    while len(ch) < n:                               # empty cells: the point farthest from the chosen ones
        d = np.linalg.norm(X[:, None, :] - X[ch][None, :, :], axis=2).min(1)
        k = int(d.argmax())
        if d[k] < 1.0:
            break
        ch.append(k)
    return ch[:n + 2]


# =====================================================================
#                          check page: tiles, data
# =====================================================================
def _even(im, m):
    h, w = m.shape
    ph, pw = h % 2, w % 2
    if ph or pw:
        im = cv2.copyMakeBorder(im, 0, ph, 0, pw, cv2.BORDER_CONSTANT,
                                value=(FILL,) * 3 if im.ndim == 3 else FILL)
        m = cv2.copyMakeBorder(m, 0, ph, 0, pw, cv2.BORDER_CONSTANT, value=0)
    return im, m


def _half(im, m):
    im, m = _even(im, m)
    h, w = m.shape
    return (cv2.resize(im, (w // 2, h // 2), interpolation=cv2.INTER_AREA),
            cv2.resize(m, (w // 2, h // 2), interpolation=cv2.INTER_AREA))


def write_pyramid(img, mask, out_dir, first=0, q0=88, q=85, step=None):
    """512-pixel JPEG tiles of a picture and of its halved copies: <out_dir>/<level>/<tx>_<ty>.jpg.
    Level l has pixels of 2**l pixels of the orthomosaic picture exactly (odd sizes are padded before
    halving), so a place has the same coordinates on every level. Tiles without a picture are not written.
    Returns (levels for the page, mask of the last level)."""
    levels, l, im, m = [], first, img, mask
    total = float(max(1, mask.size))
    while True:
        h, w = m.shape
        nx, ny = -(-w // TILE), -(-h // TILE)
        d = os.path.join(out_dir, str(l))
        os.makedirs(d, exist_ok=True)
        ex = []
        for ty in range(ny):
            if step is not None and l == first:
                step(ty / float(ny) * 0.75)
            for tx in range(nx):
                if not m[ty * TILE:(ty + 1) * TILE, tx * TILE:(tx + 1) * TILE].any():
                    ex.append("0")
                    continue
                ok, buf = cv2.imencode(".jpg", im[ty * TILE:(ty + 1) * TILE, tx * TILE:(tx + 1) * TILE],
                                       [cv2.IMWRITE_JPEG_QUALITY, q0 if l == first else q])
                if not ok:
                    raise RuntimeError("picture tile not written")
                buf.tofile(os.path.join(d, "%d_%d.jpg" % (tx, ty)))
                ex.append("1")
        levels.append({"l": l, "w": int(w), "h": int(h), "nx": int(nx), "ny": int(ny), "ex": "".join(ex)})
        if max(w, h) <= TILE:
            if step is not None:
                step(1.0)
            return levels, m
        im, m = _half(im, m)
        l += 1


def level1_shape(h, w):
    """Size of level 1 of the pyramid of a picture h x w."""
    return (h + 1) // 2, (w + 1) // 2


def shaded_relief(z, res, res_picture, shape1):
    """Shaded relief lit from the north-west for the check page, on the grid of level 1 of the picture
    (pixels of 2 * res_picture). z: height grid with cells of `res`, same top left corner as the picture.
    Returns (uint8 picture, mask)."""
    z0, m = _filled(z)
    zs = cv2.GaussianBlur(z0, (0, 0), max(0.5, 0.05 / res))
    gy, gx = np.gradient(zs, res)
    sh = np.clip(127 + 170 * (gx + gy) / math.sqrt(2) / np.sqrt(1 + gx ** 2 + gy ** 2), 0, 255).astype(np.uint8)
    ok = cv2.erode((m > 0).astype(np.uint8) * 255, np.ones((3, 3), np.uint8))
    f = res / (2.0 * res_picture)
    h, w = sh.shape
    nw, nh = max(1, int(round(w * f))), max(1, int(round(h * f)))
    sh = cv2.resize(sh, (nw, nh), interpolation=cv2.INTER_LINEAR)
    ok = cv2.resize(ok, (nw, nh), interpolation=cv2.INTER_NEAREST)
    H1, W1 = shape1
    out, om = np.full((H1, W1), FILL, np.uint8), np.zeros((H1, W1), np.uint8)
    hh, ww = min(H1, nh), min(W1, nw)
    out[:hh, :ww] = sh[:hh, :ww]
    om[:hh, :ww] = ok[:hh, :ww]
    out[om == 0] = FILL
    return out, om


def overlap_gap(mask_a, cell_a, mask_b, cell_b, T0):
    """Do two pictures share ground when B is placed by T0 (A metres -> B metres, [Re a, Im a, tx, ty])?
    Masks are coarse (last level of the pyramid), cell_*: metres per mask pixel.
    Returns (share of the smaller picture that is covered, gap between the pictures in metres)."""
    ra, ca = np.nonzero(mask_a > 127)
    rb, cb = np.nonzero(mask_b > 127)
    if not len(ra) or not len(rb):
        return 0.0, 0.0
    a = complex(T0[0], T0[1])
    sc = abs(a)
    z = a * ((ca + 0.5) * cell_a + 1j * (ra + 0.5) * cell_a) + complex(T0[2], T0[3])
    col, row = np.floor(z.real / cell_b).astype(np.int64), np.floor(z.imag / cell_b).astype(np.int64)
    big = cv2.dilate((mask_b > 127).astype(np.uint8), np.ones((3, 3), np.uint8))
    w = (col >= 0) & (row >= 0) & (col < big.shape[1]) & (row < big.shape[0])
    inn = int(big[row[w], col[w]].sum())
    area = min(len(ra) * cell_a ** 2, len(rb) * cell_b ** 2 / sc ** 2)
    if inn:
        return min(1.0, inn * cell_a ** 2 / area), 0.0
    za = z[::max(1, len(z) // 1500)]
    zb = ((cb + 0.5) * cell_b + 1j * (rb + 0.5) * cell_b)[::max(1, len(rb) // 1500)]
    return 0.0, float(abs(za[:, None] - zb[None, :]).min() / sc)


def write_data_js(path, data):
    """data.js of the check page: one assignment, read by a script tag (works from a folder and from a server)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write("window.SP_DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n")


# =====================================================================
#                             self-check
# =====================================================================
def synthetic_check(scale=1.03, turn_deg=2.0, size=1500, res=0.02):
    """Two pictures of the same random ground, the second one enlarged and turned: features, matching and
    fit must give the scale back. Returns (measured scale, expected scale, number of control points)."""
    rng = np.random.default_rng(7)
    g = np.zeros((size, size), np.float32)
    for s, a in ((2, 20.0), (6, 30.0), (20, 40.0), (60, 40.0)):
        g += a * s * cv2.GaussianBlur(rng.standard_normal((size, size)).astype(np.float32), (0, 0), s)
    g = cv2.normalize(g, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    M = cv2.getRotationMatrix2D((size / 2.0, size / 2.0), turn_deg, scale)
    h = cv2.warpAffine(g, M, (size, size), flags=cv2.INTER_LINEAR, borderValue=0)
    mh = cv2.warpAffine(np.full((size, size), 255, np.uint8), M, (size, size), flags=cv2.INTER_NEAREST, borderValue=0)
    fa = picture_features(g, np.full((size, size), 255, np.uint8), res, 0.0, size * res)
    fb = picture_features(h, mh, res, 0.0, size * res)
    m = match([fa], [fb])
    if "error" in m:
        raise RuntimeError(m["error"])
    top = np.array([0.0, size * res])
    f = fit((m["P"] - top) * (1, -1), (m["Q"] - top) * (1, -1))
    return f["scale"], scale, m["n"]
