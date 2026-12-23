"""Saving snapshots and drawing debug overlays."""
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from . import runtime


def save_image(img: np.ndarray, ts: datetime, tag: str, suffix: str = "") -> str:
    """Save under snapshot_dir/YYYY/MM/DD/; returns the path relative to snapshot_dir."""
    name = f"{ts.strftime('%H%M%S')}{ts.microsecond // 1000:03d}_{tag}{suffix}.jpg"
    rel = Path(ts.strftime("%Y/%m/%d")) / name
    full = Path(runtime.cfg["snapshot_dir"]) / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(full), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return rel.as_posix()


def annotate(img: np.ndarray, res) -> np.ndarray:
    out = img.copy()
    if res.box:
        x1, y1, x2, y2 = res.box
        col = (0, 160, 0) if res.status == "ok" else (0, 140, 255)
        cv2.rectangle(out, (x1, y1), (x2, y2), col, 3)
        cv2.putText(out, f"{res.plate} ({res.confidence})", (x1, max(20, y1 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, col, 2)
    return out
