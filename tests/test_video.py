import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import BLUE_PLATE, RED_PLATE, paint
from garage import app as A
from garage import camera_worker as cw
from garage import runtime


@pytest.fixture
def client(env, monkeypatch, tmp_path):
    monkeypatch.setattr(cw, "start", lambda cam: None)
    monkeypatch.setitem(runtime.cfg, "upload_dir", str(tmp_path / "up"))
    return TestClient(A.app)


def make_video(path, schedule, frames=120, fps=10):
    """schedule: [(kind, first_frame, last_frame, y)] - a textured block drives left to right while active."""
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (320, 240))
    for i in range(frames):
        f = np.full((240, 320, 3), 120, np.uint8)
        for kind, a, b, y in schedule:
            if a <= i <= b:
                paint(f, 10 + (i - a) * 4, y, 70, 40, kind, seed=a)
        w.write(f)
    w.release()


def wait_job(client, jid, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{jid}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def post_video(client, path, name="clip.avi", direction="entry"):
    with open(path, "rb") as f:
        return client.post("/api/upload-video", data={"direction": direction, "timestamp": "2026-12-22T10:00"},
                           files={"file": (name, f, "video/x-msvideo")})


def test_single_vehicle_video(client, tmp_path):
    p = tmp_path / "a.avi"
    make_video(p, [("red", 10, 50, 100)], frames=70)
    j = wait_job(client, post_video(client, p).json()["job_id"])
    assert j["status"] == "done", j
    r = j["result"]
    assert [v["plate"] for v in r["vehicles"]] == [RED_PLATE]
    assert r["frames_scanned"] >= 20 and r["timeline"] and r["vehicles"][0]["record"]["note"] == "ok"
    assert not list((tmp_path / "up").glob("*"))           # the uploaded file is cleaned up


def test_three_vehicles_one_after_another_and_one_returning_is_merged(client, tmp_path):
    p = tmp_path / "b.avi"
    # red, then blue, then red again (a gap long enough to break the track): 2 distinct plates
    make_video(p, [("red", 5, 30, 60), ("blue", 45, 75, 140), ("red", 90, 115, 60)], frames=130)
    j = wait_job(client, post_video(client, p).json()["job_id"])
    vs = j["result"]["vehicles"]
    assert sorted(v["plate"] for v in vs) == sorted([RED_PLATE, BLUE_PLATE]), vs
    assert [v["t_first"] for v in vs] == sorted(v["t_first"] for v in vs)
    visits = client.get("/api/visits").json()
    assert len(visits) == 2 and {v["plate"] for v in visits} == {RED_PLATE, BLUE_PLATE}


def test_two_vehicles_in_view_together(client, tmp_path):
    p = tmp_path / "c.avi"
    make_video(p, [("red", 5, 45, 30), ("blue", 15, 55, 150)], frames=70)
    j = wait_job(client, post_video(client, p).json()["job_id"])
    assert sorted(v["plate"] for v in j["result"]["vehicles"]) == sorted([RED_PLATE, BLUE_PLATE])
    assert any(x["n"] == 2 for x in j["result"]["timeline"])          # both were visible at once


def test_video_without_plate_reports_message_and_records_nothing(client, env, tmp_path):
    env.status = "not_found"
    p = tmp_path / "d.avi"
    make_video(p, [("red", 5, 30, 60)], frames=40)
    r = wait_job(client, post_video(client, p).json()["job_id"])["result"]
    assert r["vehicles"] == [] and "No number plate" in r["message"]
    assert client.get("/api/visits").json() == []


def test_bad_video_type_and_unreadable_file(client, tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("hi")
    assert post_video(client, p, name="x.txt").status_code == 400
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a video")
    j = wait_job(client, post_video(client, bad, name="broken.mp4").json()["job_id"])
    assert j["status"] == "error" and "Could not open" in j["error"]
