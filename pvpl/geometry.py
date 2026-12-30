# -*- coding: utf-8 -*-
"""Polygons and masks: overlap, duplicate removal, contours, measurements."""
import math

import numpy as np

from .models import IOM_THR


def poly_overlap(p1, p2):
    """(IoU, intersection over the smaller area) of two pixel polygons, via rasterization."""
    import cv2
    x0 = int(math.floor(min(p1[:, 0].min(), p2[:, 0].min()))) - 1
    y0 = int(math.floor(min(p1[:, 1].min(), p2[:, 1].min()))) - 1
    x1 = int(math.ceil(max(p1[:, 0].max(), p2[:, 0].max()))) + 1
    y1 = int(math.ceil(max(p1[:, 1].max(), p2[:, 1].max()))) + 1
    a = np.zeros((y1 - y0, x1 - x0), np.uint8)
    b = a.copy()
    cv2.fillPoly(a, [np.round(p1 - [x0, y0]).astype(np.int32)], 1)
    cv2.fillPoly(b, [np.round(p2 - [x0, y0]).astype(np.int32)], 1)
    inter = float(np.logical_and(a, b).sum())
    uni = float(np.logical_or(a, b).sum())
    mn = float(min(a.sum(), b.sum()))
    return (inter / uni if uni else 0.0), (inter / mn if mn else 0.0)


def merge_duplicates(items, key="poly", score="conf", iou_thr=0.5, iom_thr=IOM_THR):
    """A seal may be found in several overlapping windows: keep the best one.
    items — list of dicts with a polygon in items[i][key] (common pixel coordinates)."""
    if not items:
        return []
    boxes = np.array([[d[key][:, 0].min(), d[key][:, 1].min(), d[key][:, 0].max(), d[key][:, 1].max()]
                      for d in items])
    scores = np.array([d[score] for d in items])
    removed = np.zeros(len(items), bool)
    keep = []
    for a in scores.argsort()[::-1]:
        if removed[a]:
            continue
        keep.append(a)
        xx1 = np.maximum(boxes[a, 0], boxes[:, 0]); yy1 = np.maximum(boxes[a, 1], boxes[:, 1])
        xx2 = np.minimum(boxes[a, 2], boxes[:, 2]); yy2 = np.minimum(boxes[a, 3], boxes[:, 3])
        for b in np.where((xx2 > xx1) & (yy2 > yy1) & ~removed)[0]:
            if b == a:
                continue
            iou, iom = poly_overlap(items[a][key], items[b][key])
            if iou > iou_thr or iom > iom_thr:
                removed[b] = True
    return [items[i] for i in keep]


def mask_to_polygon(mask, eps=1.0, min_area=0):
    """Largest outer contour of a mask -> Nx2 polygon (pixels) or None."""
    import cv2
    cs = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cs = cs[0] if len(cs) == 2 else cs[1]
    if not cs:
        return None
    c = max(cs, key=cv2.contourArea)
    if cv2.contourArea(c) < max(min_area, 1):
        return None
    c = cv2.approxPolyDP(c, eps, True).reshape(-1, 2).astype(np.float64)
    return c if len(c) >= 3 else None


def mask_to_polygons(mask, eps=1.0, min_area=0):
    """All outer contours of a mask (no holes) -> list of polygons."""
    import cv2
    cs = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cs = cs[0] if len(cs) == 2 else cs[1]
    out = []
    for c in cs:
        if cv2.contourArea(c) < max(min_area, 1):
            continue
        c = cv2.approxPolyDP(c, eps, True).reshape(-1, 2).astype(np.float64)
        if len(c) >= 3:
            out.append(c)
    return out


def raster_poly(poly, shape, offset=(0.0, 0.0)):
    import cv2
    m = np.zeros(shape, np.uint8)
    cv2.fillPoly(m, [np.round(poly - np.asarray(offset)).astype(np.int32)], 1)
    return m


def near_no_image(alpha, poly, margin_px):
    """Is there a pixel without image (alpha 0) inside the polygon or closer than margin_px to it.
    alpha — (H, W) uint8, poly — Nx2 in the same pixels; pixels outside the array are not looked at."""
    import cv2
    H, W = alpha.shape[:2]
    m = max(0, int(math.ceil(margin_px)))
    x0 = max(0, int(math.floor(poly[:, 0].min())) - m - 1); y0 = max(0, int(math.floor(poly[:, 1].min())) - m - 1)
    x1 = min(W, int(math.ceil(poly[:, 0].max())) + m + 2); y1 = min(H, int(math.ceil(poly[:, 1].max())) + m + 2)
    if x1 <= x0 or y1 <= y0:
        return False
    mask = raster_poly(poly, (y1 - y0, x1 - x0), (x0, y0))
    if m > 0:
        mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * m + 1, 2 * m + 1)))
    return bool(np.logical_and(mask > 0, alpha[y0:y1, x0:x1] == 0).any())


def measure(poly_px, res_m):
    """Area, length and width (minimum rotated rectangle), meters."""
    import cv2
    p = (poly_px - poly_px.mean(0)).astype(np.float32)
    (_, _), (w, h), _ = cv2.minAreaRect(p)
    return {"area_m2": float(cv2.contourArea(p)) * res_m * res_m,
            "length_m": float(max(w, h)) * res_m, "width_m": float(min(w, h)) * res_m}


def point_in_polys(x, y, polys):
    """Is point (x, y) inside any of the polygons (any coordinates, float64)."""
    import cv2
    for p in polys:
        o = p.mean(0)
        if cv2.pointPolygonTest((p - o).astype(np.float32), (float(x - o[0]), float(y - o[1])), False) >= 0:
            return True
    return False
