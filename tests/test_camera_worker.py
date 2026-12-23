import threading
import time

import cv2
import numpy as np

from garage import camera_worker as cw
from garage import runtime


class FakeCap:
    """Real-time fake camera: static scene, then a moving block (a 'vehicle'), then static again."""
    def __init__(self, static_before=45, moving=30, static_after=45):
        self.frames = []
        base = np.full((240, 320, 3), 120, np.uint8)
        for _ in range(static_before):
            self.frames.append(base.copy())
        for i in range(moving):
            f = base.copy()
            cv2.rectangle(f, (10 + i * 8, 60), (110 + i * 8, 200), (20, 20, 220), -1)
            self.frames.append(f)
        for _ in range(static_after):
            self.frames.append(base.copy())
        self.i = -1

    def grab(self):
        time.sleep(0.02)
        self.i += 1
        return self.i < len(self.frames)

    def retrieve(self):
        return True, self.frames[self.i]


def make_worker(env, direction="entry"):
    cam = dict(id=7, name="Gate", rtsp_url="rtsp://x", direction=direction)
    w = cw.CameraWorker(cam)
    w.tune.update(analysis_interval=0.04, quiet_seconds=0.4, sample_interval=0.1, motion_ratio=0.015)
    return w


def run_watch(w):
    threading.Thread(target=w._process_loop, daemon=True).start()
    w._watch(FakeCap())
    for _ in range(100):          # wait for the processing thread to finish the burst
        if w.stats["events"] or "no plate" in w.stats["last_result"]:
            break
        time.sleep(0.05)
    w._stop.set()


def test_motion_burst_records_entry_event(env):
    w = make_worker(env)
    run_watch(w)
    assert w.stats["bursts"] == 1 and w.stats["events"] == 1
    conn = runtime.db()
    v = conn.execute("SELECT * FROM visits").fetchone()
    e = conn.execute("SELECT * FROM events").fetchone()
    assert v["plate"] == "MH18AA8909" and v["status"] == "open" and v["source"] == "camera"
    assert e["camera_id"] == "7" and e["direction"] == "entry" and e["snapshot_path"]


def test_exit_camera_closes_the_visit(env):
    run_watch(make_worker(env, "entry"))
    w2 = make_worker(env, "exit")
    w2.tune["max_frames"] = 10
    # exit is a different burst; bypass the duplicate cooldown window used for same direction only
    run_watch(w2)
    conn = runtime.db()
    v = conn.execute("SELECT * FROM visits").fetchone()
    assert v["status"] == "closed" and v["exit_time"]


def test_motion_without_plate_logs_nothing(env):
    env.status = "not_found"
    w = make_worker(env)
    run_watch(w)
    assert w.stats["events"] == 0 and "no plate" in w.stats["last_result"]
    assert runtime.db().execute("SELECT COUNT(*) n FROM events").fetchone()["n"] == 0


def test_mask_and_validate_urls():
    assert cw.mask_url("rtsp://admin:secret@10.0.0.5:554/s1") == "rtsp://admin:***@10.0.0.5:554/s1"
    assert "secret" not in cw.mask_url("rtsp://admin:secret@10.0.0.5/s1")
    assert cw.valid_source("rtsp://10.0.0.5/s1") and cw.valid_source("0")
    assert not cw.valid_source("not a url") and not cw.valid_source("")
