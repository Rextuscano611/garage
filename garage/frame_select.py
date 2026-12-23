"""Scoring plate sightings: which ones are clear enough to read well."""
import math

import cv2
import numpy as np


def box_score(img: np.ndarray, box: tuple, conf: float) -> float:
    """0 = unusable. Higher = bigger, sharper, more confidently detected plate. box = (x1,y1,x2,y2)."""
    h, w = img.shape[:2]
    x1, y1, x2, y2 = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    if x2 - x1 < 8 or y2 - y1 < 4:
        return 0.0
    gray = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=160 / gray.shape[1], fy=160 / gray.shape[1])   # same scale for every sighting
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    return float(conf) * math.sqrt((x2 - x1) * (y2 - y1)) * math.log1p(sharp)


def frame_score(locate, img: np.ndarray) -> float:
    """Score of the best plate in a frame. locate(img) -> object with x1,y1,x2,y2,score, or None."""
    b = locate(img)
    return 0.0 if b is None else box_score(img, (b.x1, b.y1, b.x2, b.y2), b.score)


def top_k(scores: list[float], k: int, min_gap: int = 1) -> list[int]:
    """Indices of the k best items, in order, skipping near-duplicate neighbours."""
    chosen: list[int] = []
    for i in sorted(range(len(scores)), key=lambda i: -scores[i]):
        if scores[i] <= 0 or len(chosen) >= k:
            break
        if all(abs(i - j) > min_gap for j in chosen):
            chosen.append(i)
    return sorted(chosen)
