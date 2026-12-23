import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from garage import app as A
from garage import camera_worker as cw
from garage import runtime


@pytest.fixture
def client(env, monkeypatch, tmp_path):
    monkeypatch.setattr(cw, "start", lambda cam: None)
    monkeypatch.setitem(runtime.cfg, "upload_dir", str(tmp_path / "up"))
    return TestClient(A.app)


def make_video(path, frames=30, fps=10):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (160, 120))
    rng = np.random.default_rng(0)
    for _ in range(frames):
        w.write(rng.integers(0, 255, (120, 160, 3), dtype=np.uint8))   # noisy = "sharp", so it scores
    w.release()


def wait_job(client, jid, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def post_video(client, path, name="clip.avi", direction="entry"):
    with open(path, "rb") as f:
        return client.post("/api/upload-video", data={"direction": direction, "timestamp": "2026-12-22T10:05"},
                           files={"file": (name, f, "video/x-msvideo")})


def test_video_job_picks_frames_reads_and_records(client, tmp_path):
    p = tmp_path / "clip.avi"
    make_video(p)
    r = post_video(client, p)
    assert r.status_code == 200
    j = wait_job(client, r.json()["job_id"])
    assert j["status"] == "done", j
    res = j["result"]
    assert res["plate"] == "MH18AA8909" and res["frames_scanned"] >= 5 and 1 <= len(res["picked"]) <= 8
    assert res["timeline"] and res["record"]["note"] == "ok"
    v = client.get("/api/visits").json()
    assert len(v) == 1 and v[0]["plate"] == "MH18AA8909" and v[0]["source"] == "upload"
    assert not list((tmp_path / "up").glob("*"))           # the uploaded file is cleaned up


def test_video_without_plate_reports_message_and_records_nothing(client, env, tmp_path):
    env.status = "not_found"
    p = tmp_path / "clip.avi"
    make_video(p, frames=15)
    j = wait_job(client, post_video(client, p).json()["job_id"])
    assert j["status"] == "done" and "No number plate" in j["result"]["message"]
    assert client.get("/api/visits").json() == []


def test_bad_video_type_and_unreadable_file(client, tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("hi")
    assert post_video(client, p, name="x.txt").status_code == 400
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a video")
    j = wait_job(client, post_video(client, bad, name="broken.mp4").json()["job_id"])
    assert j["status"] == "error" and "Could not open" in j["error"]
