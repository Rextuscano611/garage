import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from garage import app as A
from garage import camera_worker as cw


@pytest.fixture
def client(env, monkeypatch, tmp_path):
    monkeypatch.setattr(A, "SNAP", tmp_path / "snaps")
    monkeypatch.setattr(cw, "start", lambda cam: None)   # never open real streams in API tests
    monkeypatch.setattr(cw, "stop", lambda cid: None)
    return TestClient(A.app)


IMG = cv2.imencode(".jpg", np.zeros((120, 160, 3), np.uint8))[1].tobytes()
FILES = [("files", ("a.jpg", IMG, "image/jpeg"))]


def test_upload_entry_exit_visit_and_dashboard(client):
    r = client.post("/api/upload", data={"direction": "entry", "timestamp": "2026-12-22T10:05"}, files=FILES)
    assert r.status_code == 200 and r.json()["plate"] == "MH18AA8909"
    r = client.post("/api/upload", data={"direction": "exit", "timestamp": "2026-12-22T12:40"}, files=FILES)
    assert r.json()["record"]["note"] == "ok"
    v = client.get("/api/visits").json()
    assert len(v) == 1 and v[0]["status"] == "closed"
    d = client.get(f"/api/visits/{v[0]['id']}").json()
    assert len(d["events"]) == 2
    dash = client.get("/api/dashboard").json()
    assert dash["inside_now"] == [] and len(dash["hourly"]) == 24
    assert "MH18AA8909" in client.get("/api/visits.csv").text
    assert client.get("/api/visits?q=mh18").json()[0]["plate"] == "MH18AA8909"
    assert client.get("/api/visits?date_from=2026-12-22&date_to=2026-12-22").json()
    assert client.get("/api/visits?date_from=2026-12-23").json() == []


def test_unreadable_goes_to_review_and_can_be_fixed(client, env):
    env.status = "not_found"
    client.post("/api/upload", data={"direction": "entry"}, files=FILES)
    rv = client.get("/api/review").json()
    assert len(rv) == 1 and rv[0]["plate"] is None
    assert client.patch(f"/api/visits/{rv[0]['id']}", json={"plate": "nonsense"}).status_code == 422
    assert client.patch(f"/api/visits/{rv[0]['id']}", json={"plate": "mh 12 ab 1234"}).json()["plate"] == "MH12AB1234"
    assert client.get("/api/review").json() == []


def test_camera_crud_masks_password_and_keeps_url_on_edit(client):
    assert client.post("/api/cameras", json={"name": "G", "rtsp_url": "garbage"}).status_code == 422
    cid = client.post("/api/cameras", json={"name": "Gate in", "rtsp_url": "rtsp://u:pw123@10.0.0.9/s1",
                                            "direction": "entry", "detect": True}).json()["id"]
    c = client.get("/api/cameras").json()[0]
    assert "pw123" not in str(c) and c["url_masked"] == "rtsp://u:***@10.0.0.9/s1" and c["detect"] is True
    client.put(f"/api/cameras/{cid}", json={"name": "Gate in", "rtsp_url": "", "direction": "exit", "detect": False})
    c = client.get("/api/cameras").json()[0]
    assert c["direction"] == "exit" and c["detect"] is False and c["url_masked"].endswith("10.0.0.9/s1")
    assert client.delete(f"/api/cameras/{cid}").status_code == 200
    assert client.get("/api/cameras").json() == []


def test_camera_test_endpoint_reports_failure_cleanly(client, monkeypatch):
    monkeypatch.setattr(cw, "grab_frame", lambda url, timeout=15: (None, "could not open the stream"))
    r = client.post("/api/cameras/test", json={"rtsp_url": "rtsp://10.0.0.9/s1"}).json()
    assert r == {"ok": False, "error": "could not open the stream"}
    frame = np.zeros((90, 160, 3), np.uint8)
    monkeypatch.setattr(cw, "grab_frame", lambda url, timeout=15: (frame, None))
    r = client.post("/api/cameras/test", json={"rtsp_url": "0"}).json()
    assert r["ok"] and r["width"] == 160


def test_pages_load(client):
    for p in ("/", "/static/app.js", "/static/app.css"):
        assert client.get(p).status_code == 200
