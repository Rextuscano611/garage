import threading
import time

import numpy as np

from conftest import BLUE_PLATE, RED_PLATE, paint
from garage import camera_worker as cw
from garage import runtime


class FakeCap:
    """Real-time fake camera: static scene, then 'vehicles' (textured blocks) drive through, then static."""
    def __init__(self, vehicles=("red",), static_before=45, moving=30, static_after=45):
        base = np.full((240, 320, 3), 120, np.uint8)
        self.frames = [base.copy() for _ in range(static_before)]
        for i in range(moving):
            f = base.copy()
            for n, kind in enumerate(vehicles):
                paint(f, 10 + i * 8, 20 + n * 100, 70, 40, kind, seed=n)
            self.frames.append(f)
        self.frames += [base.copy() for _ in range(static_after)]
        self.i = -1

    def grab(self):
        time.sleep(0.02)
        self.i += 1
        return self.i < len(self.frames)

    def retrieve(self):
        return True, self.frames[self.i]


def make_worker(direction="entry"):
    w = cw.CameraWorker(dict(id=7, name="Gate", rtsp_url="rtsp://x", direction=direction))
    w.tune.update(analysis_interval=0.04, quiet_seconds=0.4, motion_ratio=0.015)
    return w


def run_watch(w, vehicles=("red",)):
    threading.Thread(target=w._process_loop, daemon=True).start()
    w._watch(FakeCap(vehicles))
    for _ in range(200):          # wait for the processing thread to finish the burst
        if w.stats["events"] or "no readable" in w.stats["last_result"]:
            break
        time.sleep(0.05)
    w._stop.set()


def test_motion_burst_records_entry_event(env):
    w = make_worker()
    run_watch(w)
    assert w.stats["bursts"] == 1 and w.stats["events"] == 1
    conn = runtime.db()
    v = conn.execute("SELECT * FROM visits").fetchone()
    e = conn.execute("SELECT * FROM events").fetchone()
    assert v["plate"] == RED_PLATE and v["status"] == "open" and v["source"] == "camera"
    assert e["camera_id"] == "7" and e["direction"] == "entry" and e["snapshot_path"]


def test_two_vehicles_in_one_burst_are_logged_separately(env):
    w = make_worker()
    run_watch(w, vehicles=("red", "blue"))
    assert w.stats["events"] == 2
    plates = {r["plate"] for r in runtime.db().execute("SELECT plate FROM visits")}
    assert plates == {RED_PLATE, BLUE_PLATE}


def test_exit_camera_closes_the_visit(env):
    run_watch(make_worker("entry"))
    run_watch(make_worker("exit"))
    v = runtime.db().execute("SELECT * FROM visits").fetchone()
    assert v["status"] == "closed" and v["exit_time"]


def test_motion_without_plate_logs_nothing(env):
    env.status = "not_found"
    w = make_worker()
    run_watch(w)
    assert w.stats["events"] == 0 and "no readable" in w.stats["last_result"]
    assert runtime.db().execute("SELECT COUNT(*) n FROM events").fetchone()["n"] == 0


def test_mask_and_validate_urls():
    assert cw.mask_url("rtsp://admin:secret@10.0.0.5:554/s1") == "rtsp://admin:***@10.0.0.5:554/s1"
    assert "secret" not in cw.mask_url("rtsp://admin:secret@10.0.0.5/s1")
    assert cw.valid_source("rtsp://10.0.0.5/s1") and cw.valid_source("0")
    assert not cw.valid_source("not a url") and not cw.valid_source("")
