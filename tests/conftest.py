import numpy as np
import pytest

from garage import runtime
from garage.anpr.engine import Box, PlateResult


class FakeReader:
    """Stands in for the real plate models (those only run where they are installed)."""
    def __init__(self, plate="MH18AA8909", status="ok", conf=0.9):
        self.plate, self.status, self.conf = plate, status, conf

    def locate(self, img):
        if self.status == "not_found":
            return None
        h, w = img.shape[:2]
        return Box(0, 0, w, h, 0.9, "yolo-full")

    def read(self, img):
        if self.status == "not_found":
            return PlateResult("not_found")
        return PlateResult(self.status, self.plate, self.plate, self.conf, (5, 5, 60, 30),
                           np.zeros((30, 90, 3), np.uint8),
                           [dict(plate=self.plate, raw=self.plate, mode="1-line/fast", score=self.conf,
                                 source="yolo-full", box=(1, 1, 2, 2))])


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setitem(runtime.cfg, "database", str(tmp_path / "t.db"))
    monkeypatch.setitem(runtime.cfg, "snapshot_dir", str(tmp_path / "snaps"))
    fake = FakeReader()
    monkeypatch.setattr(runtime, "_reader", fake)
    return fake
