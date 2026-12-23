import numpy as np
import pytest

from garage import runtime
from garage.anpr.engine import Box, PlateResult

RED_PLATE, BLUE_PLATE = "MH12AB1111", "KA03CD2222"


def paint(img, x, y, w, h, kind, seed=0):
    """Draw a textured 'plate' block: kind 'red' or 'blue'. Texture makes it count as sharp."""
    rng = np.random.default_rng(seed)
    blk = rng.integers(0, 60, (h, w, 3), dtype=np.uint8)
    blk[:, :, 2 if kind == "red" else 0] = rng.integers(160, 255, (h, w), dtype=np.uint8)   # BGR channel
    H, W = img.shape[:2]
    x2, y2 = min(W, x + w), min(H, y + h)
    if x < W and y < H and x2 > max(0, x):
        img[max(0, y):y2, max(0, x):x2] = blk[max(0, y) - y:y2 - y, max(0, x) - x:x2 - x]


def _masks(img):
    b, g, r = img[:, :, 0].astype(int), img[:, :, 1].astype(int), img[:, :, 2].astype(int)
    return {"red": (r > 150) & (g < 100) & (b < 100), "blue": (b > 150) & (g < 100) & (r < 100)}


class FakeReader:
    """Stands in for the real plate models. It 'finds' red/blue textured blocks as plates;
    images with none of those fall back to a fixed plate (used by the photo-upload tests)."""
    def __init__(self, plate="MH18AA8909", status="ok", conf=0.9):
        self.plate, self.status, self.conf = plate, status, conf

    def _boxes(self, img):
        out = []
        for kind, m in _masks(img).items():
            ys, xs = np.where(m)
            if len(xs) > 150:
                out.append(Box(int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1, 0.9, kind))
        return out

    def locate_all(self, img):
        return [] if self.status == "not_found" else self._boxes(img)

    def locate(self, img):
        b = self.locate_all(img)
        return b[0] if b else None

    def read(self, img):
        if self.status == "not_found":
            return PlateResult("not_found")
        masks = {k: int(m.sum()) for k, m in _masks(img).items()}
        if max(masks.values()) > 150:
            plate = RED_PLATE if masks["red"] >= masks["blue"] else BLUE_PLATE
        elif img.mean() > 0 and img.std() > 0:        # a textured frame without blocks: nothing readable
            return PlateResult("not_found")
        else:
            plate = self.plate                          # plain test image from the photo-upload tests
        return PlateResult(self.status, plate, plate, self.conf, (5, 5, 60, 30), np.zeros((30, 90, 3), np.uint8),
                           [dict(plate=plate, raw=plate, mode="1-line/fast", score=self.conf,
                                 source="yolo-full", box=(1, 1, 2, 2))])


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setitem(runtime.cfg, "database", str(tmp_path / "t.db"))
    monkeypatch.setitem(runtime.cfg, "snapshot_dir", str(tmp_path / "snaps"))
    fake = FakeReader()
    monkeypatch.setattr(runtime, "_reader", fake)
    return fake
