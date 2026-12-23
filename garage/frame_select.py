"""Choose the frames of a video / motion burst that are most likely to give a correct plate read."""
import math

import cv2
import numpy as np


def frame_score(locate, img: np.ndarray) -> float:
    """0 = no plate seen. Higher = bigger, sharper, more confidently detected plate.

    locate(img) -> object with x1,y1,x2,y2,score, or None (cheap detector-only pass).
    """
    box = locate(img)
    if box is None:
        return 0.0
    h, w = img.shape[:2]
    x1, y1, x2, y2 = max(0, box.x1), max(0, box.y1), min(w, box.x2), min(h, box.y2)
    if x2 - x1 < 8 or y2 - y1 < 4:
        return 0.0
    gray = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=160 / gray.shape[1], fy=160 / gray.shape[1])   # same scale for every frame
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    return float(box.score) * math.sqrt((x2 - x1) * (y2 - y1)) * math.log1p(sharp)


def top_k(scores: list[float], k: int, min_gap: int = 1) -> list[int]:
    """Indices of the k best frames, in time order, skipping near-duplicate neighbours."""
    chosen: list[int] = []
    for i in sorted(range(len(scores)), key=lambda i: -scores[i]):
        if scores[i] <= 0 or len(chosen) >= k:
            break
        if all(abs(i - j) > min_gap for j in chosen):
            chosen.append(i)
    return sorted(chosen)
