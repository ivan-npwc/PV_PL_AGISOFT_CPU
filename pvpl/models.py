# -*- coding: utf-8 -*-
"""Loading and running the three ONNX models on CPU. All image inputs are RGB uint8."""
import json
import math
import os

import numpy as np


def load_meta(onnx_path):
    jp = os.path.splitext(onnx_path)[0] + ".json"
    if os.path.exists(jp):
        with open(jp, encoding="utf-8") as f:
            return json.load(f)
    return {}


def make_session(path, threads=0):
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = int(threads) if threads else (os.cpu_count() or 4)
    so.inter_op_num_threads = 1
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(path, sess_options=so, providers=["CPUExecutionProvider"])


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40, 40)))


def _pad32(a, value=None):
    """Pad height/width up to multiples of 32 (bottom and right)."""
    h, w = a.shape[:2]
    ph, pw = (32 - h % 32) % 32, (32 - w % 32) % 32
    if not ph and not pw:
        return a
    pad = ((0, ph), (0, pw)) + ((0, 0),) * (a.ndim - 2)
    if value is None and min(h, w) > max(ph, pw):
        return np.pad(a, pad, mode="reflect")
    return np.pad(a, pad, mode="constant", constant_values=0 if value is None else value)


def _nchw(rgb):
    return np.ascontiguousarray(rgb.transpose(2, 0, 1)[None], dtype=np.float32) / 255.0


# ---------------------------------------------------------------------
class WaterModel(object):
    """Model 1: land probability per pixel (fully convolutional, any input size)."""

    def __init__(self, path, threads=0):
        self.path, self.meta = path, load_meta(path)
        self.sess = make_session(path, threads)
        self.inp = self.sess.get_inputs()[0].name

    def land_prob(self, rgb):
        h, w = rgb.shape[:2]
        x = _nchw(_pad32(rgb))
        logit = self.sess.run(None, {self.inp: x})[0][0, 0]
        return _sigmoid(logit[:h, :w]).astype(np.float32)


# ---------------------------------------------------------------------
class SealModel(object):
    """Model 2: YOLO-seg. Returns [(polygon Nx2 in window pixels, confidence)]."""

    def __init__(self, path, threads=0):
        self.path, self.meta = path, load_meta(path)
        self.sess = make_session(path, threads)
        inp = self.sess.get_inputs()[0]
        self.inp = inp.name
        size = inp.shape[2] if isinstance(inp.shape[2], int) else None
        self.size = int(size or self.meta.get("infer_imgsz") or 1280)

    def predict(self, rgb, conf=0.35, iou=0.5, min_area_px=300):
        outs = self.sess.run(None, {self.inp: _nchw(rgb)})
        pred = [o for o in outs if o.ndim == 3][0][0]
        protos = [o for o in outs if o.ndim == 4][0][0]
        return decode_yolo_seg(pred, protos, self.size, conf, iou, min_area_px)


def _nms_boxes(boxes, scores, thr):
    order = scores.argsort()[::-1]
    x1, y1, x2, y2 = boxes.T
    area = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest]); yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest]); yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        order = rest[inter / (area[i] + area[rest] - inter + 1e-9) <= thr]
    return np.array(keep, dtype=np.int64)


IOM_THR = 0.7  # masks overlapping more than 70% of the smaller one are the same seal


def decode_yolo_seg(pred, protos, size, conf=0.35, iou=0.5, min_area_px=300, max_det=300):
    """Decode YOLO-seg output: standard (4+nc+32, N) or end-to-end (N, 6+32)."""
    import cv2
    nm, hp, wp = protos.shape
    if pred.shape[0] < pred.shape[1]:
        p = pred.T
        nc = p.shape[1] - 4 - nm
        score = p[:, 4:4 + nc].max(1)
        sel = score > conf
        p, score = p[sel], score[sel]
        cx, cy, w, h = p[:, 0], p[:, 1], p[:, 2], p[:, 3]
        boxes = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], 1)
        coef = p[:, 4 + nc:]
    else:
        p = pred[pred[:, 4] > conf]
        boxes, score, coef = p[:, :4], p[:, 4], p[:, 6:]
    if len(score) == 0:
        return []
    boxes = np.clip(boxes, 0, size)
    k = _nms_boxes(boxes, score, 0.8)[:max_det]
    boxes, score, coef = boxes[k], score[k], coef[k]
    s = wp / float(size)
    low = (coef @ protos.reshape(nm, -1)).reshape(-1, hp, wp) > 0
    bx = np.round(boxes * s).astype(int)
    yy = np.arange(hp)[:, None]; xx = np.arange(wp)[None, :]
    for i in range(len(low)):
        x1, y1, x2, y2 = bx[i]
        low[i] &= (yy >= y1) & (yy < max(y2, y1 + 1)) & (xx >= x1) & (xx < max(x2, x1 + 1))
    flat = low.reshape(len(low), -1).astype(np.float32)
    inter = flat @ flat.T
    areas = flat.sum(1)
    keep, removed = [], np.zeros(len(score), bool)
    for i in score.argsort()[::-1]:
        if removed[i] or areas[i] == 0:
            continue
        keep.append(i)
        m_iou = inter[i] / (areas[i] + areas - inter[i] + 1e-9)
        m_iom = inter[i] / (np.minimum(areas[i], areas) + 1e-9)
        removed |= (m_iou > iou) | (m_iom > IOM_THR)
    result = []
    for i in keep:
        x1, y1, x2, y2 = boxes[i]
        px1 = max(0, int(math.floor(x1 * s)) - 1); py1 = max(0, int(math.floor(y1 * s)) - 1)
        px2 = min(wp, int(math.ceil(x2 * s)) + 1); py2 = min(hp, int(math.ceil(y2 * s)) + 1)
        if px2 - px1 < 1 or py2 - py1 < 1:
            continue
        crop = (coef[i] @ protos[:, py1:py2, px1:px2].reshape(nm, -1)).reshape(py2 - py1, px2 - px1)
        X0, Y0 = px1 / s, py1 / s
        W = int(round((px2 - px1) / s)); H = int(round((py2 - py1) / s))
        up = cv2.resize(crop.astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR) > 0
        bx1 = int(max(0, math.floor(x1 - X0))); by1 = int(max(0, math.floor(y1 - Y0)))
        bx2 = int(min(W, math.ceil(x2 - X0))); by2 = int(min(H, math.ceil(y2 - Y0)))
        mm = np.zeros(up.shape, np.uint8)
        mm[by1:by2, bx1:bx2] = up[by1:by2, bx1:bx2]
        cs = cv2.findContours(mm, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cs = cs[0] if len(cs) == 2 else cs[1]
        if not cs:
            continue
        c = max(cs, key=cv2.contourArea)
        if cv2.contourArea(c) < min_area_px:
            continue
        c = cv2.approxPolyDP(c, 1.0, True).reshape(-1, 2).astype(np.float64)
        if len(c) < 3:
            continue
        c[:, 0] += X0; c[:, 1] += Y0
        result.append((c, float(score[i])))
    return result


# ---------------------------------------------------------------------
class RefineModel(object):
    """Model 3: precise seal mask from a crop (RGB) and a coarse mask (0/1)."""

    def __init__(self, path, threads=0):
        self.path, self.meta = path, load_meta(path)
        self.sess = make_session(path, threads)
        self.inp = self.sess.get_inputs()[0].name

    def refine(self, rgb, coarse):
        h, w = rgb.shape[:2]
        x = np.concatenate([_nchw(_pad32(rgb)), _pad32(coarse.astype(np.float32), 0.0)[None, None]], 1)
        logit = self.sess.run(None, {self.inp: x})[0][0, 0]
        return _sigmoid(logit[:h, :w]).astype(np.float32)
