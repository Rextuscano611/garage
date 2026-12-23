"""Link plate sightings across video frames into per-vehicle tracks."""
import math
from dataclasses import dataclass, field

import cv2
import numpy as np


@dataclass
class Obs:
    idx: int
    t: float            # seconds into the video / burst
    ts: object          # datetime of the frame
    score: float
    box: tuple          # x1, y1, x2, y2
    jpeg: np.ndarray    # whole frame, JPEG-compressed (kept only for the best sightings)


@dataclass
class Track:
    id: int
    first_t: float
    first_ts: object
    last_t: float
    last_ts: object
    last_idx: int
    cx: float
    cy: float
    w: float
    vx: float = 0.0
    vy: float = 0.0
    n: int = 0                                   # frames in which this plate was seen
    top: list = field(default_factory=list)      # best sightings, at most `keep`


def _center(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, max(1.0, box[2] - box[0])


class Tracker:
    """Greedy nearest-neighbour tracking with a constant-velocity guess.

    It may split one vehicle into two tracks (fast motion, occlusion). That is harmless:
    tracks that read the same plate are merged afterwards.
    """

    def __init__(self, max_gap: int = 3, max_jump: float = 4.0, keep: int = 4):
        self.max_gap, self.max_jump, self.keep = max_gap, max_jump, keep
        self.tracks: list[Track] = []
        self._next = 1

    def update(self, idx: int, t: float, ts, img: np.ndarray, dets: list[tuple]):
        """dets: [((x1,y1,x2,y2), score), ...] for this frame."""
        alive = [tr for tr in self.tracks if 0 < idx - tr.last_idx <= self.max_gap]
        pairs = []
        for di, (box, _) in enumerate(dets):
            cx, cy, w = _center(box)
            for tr in alive:
                dt = idx - tr.last_idx
                px, py = tr.cx + tr.vx * dt, tr.cy + tr.vy * dt
                cost = math.hypot(cx - px, cy - py) / max(w, tr.w)
                if cost <= self.max_jump:
                    pairs.append((cost, di, tr))
        used_d, used_t = set(), set()
        for cost, di, tr in sorted(pairs, key=lambda p: p[0]):
            if di in used_d or id(tr) in used_t:
                continue
            used_d.add(di); used_t.add(id(tr))
            self._extend(tr, idx, t, ts, img, *dets[di])
        for di, (box, score) in enumerate(dets):
            if di in used_d:
                continue
            cx, cy, w = _center(box)
            tr = Track(self._next, t, ts, t, ts, idx, cx, cy, w)
            self._next += 1
            self.tracks.append(tr)
            self._extend(tr, idx, t, ts, img, box, score, first=True)

    def _extend(self, tr: Track, idx, t, ts, img, box, score, first=False):
        cx, cy, w = _center(box)
        if not first:
            dt = idx - tr.last_idx
            tr.vx, tr.vy = 0.5 * tr.vx + 0.5 * (cx - tr.cx) / dt, 0.5 * tr.vy + 0.5 * (cy - tr.cy) / dt
        tr.cx, tr.cy, tr.w, tr.last_idx, tr.last_t, tr.last_ts = cx, cy, w, idx, t, ts
        tr.n += 1
        if len(tr.top) < self.keep or score > min(o.score for o in tr.top):     # only encode the keepers
            ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 93])
            if ok:
                tr.top.append(Obs(idx, t, ts, score, tuple(int(v) for v in box), jpg))
                tr.top.sort(key=lambda o: -o.score)
                del tr.top[self.keep:]
