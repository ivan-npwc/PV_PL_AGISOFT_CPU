# -*- coding: utf-8 -*-
"""
pvpl — CPU prediction on orthomosaics (ONNX Runtime), independent of Metashape and of training.

Three-model chain:
  1) water_land.onnx  — land / water (U-Net): where to look for seals;
  2) seal_seg.onnx    — seals (YOLO-seg): coarse contour and confidence for every seal;
  3) seal_refine.onnx — contour refinement (U-Net: crop + coarse mask -> precise mask).

3D measurements (morpho3d.py): seal polygon (2D mask) + mesh/DEM surface -> lengths, widths,
heights above the ground, cross-section profiles, volume, girth, mass estimate.

Works with any image source through a read function
  read(xmin, ymax, w, h, rx, ry) -> (h, w, 4) uint8 RGBA array,
so the same code runs inside Metashape and on plain images.
Compatible with Python 3.8 (Metashape's built-in Python).
"""
__version__ = "0.1.0"

from .pipeline import DEFAULTS, SealPipeline  # noqa: F401
