# -*- coding: utf-8 -*-
"""Image source for the pipeline: a plain in-memory image (no georeferencing)."""
import numpy as np


class ImageReader(object):
    """An image as an "orthomosaic": pixel (u, v) covers [u*res, (u+1)*res] in x
    and [-(v+1)*res, -v*res] in y (y axis up, image top at y = 0). res is m/px."""

    def __init__(self, rgb, res_m):
        h, w = rgb.shape[:2]
        self.src = np.dstack([rgb, np.full((h, w), 255, np.uint8)])
        self.res = float(res_m)
        self.extent = (0.0, 0.0, w * self.res, -h * self.res)  # left, top, right, bottom
        self._pyr = {}

    def _level(self, sx):
        """Pre-downscaled copy for strong downsampling (avoids aliasing)."""
        import cv2
        f = 1
        while f * 2 <= sx / 1.5:
            f *= 2
        if f == 1:
            return self.src, 1
        if f not in self._pyr:
            h, w = self.src.shape[:2]
            self._pyr[f] = cv2.resize(self.src, (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)
        return self._pyr[f], f

    def __call__(self, xmin, ymax, w, h, rx, ry):
        import cv2
        sx, sy = rx / self.res, ry / self.res
        src, f = self._level(min(sx, sy))
        sxf, syf = sx / f, sy / f
        u0, v0 = xmin / self.res / f, -ymax / self.res / f   # request corner in level pixels
        M = np.float32([[sxf, 0, u0 + 0.5 * sxf - 0.5], [0, syf, v0 + 0.5 * syf - 0.5]])
        return cv2.warpAffine(src, M, (int(w), int(h)), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
