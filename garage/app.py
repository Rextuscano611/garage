"""FastAPI app: dashboard, vehicles, upload & test, review, cameras, logs."""
import asyncio
import csv
import io
import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from . import camera_worker as cams
from . import runtime
from .anpr.plate_format import normalize
from .plate_rules import clean_plate
from .runtime import TZ, cfg, db
from .snapshots import annotate, save_image
from .visits import record_event
from .voting import vote

log = logging.getLogger("garage.app")
STATIC = Path(__file__).parent / "static"
SNAP = Path(cfg["snapshot_dir"])
SNAP.mkdir(parents=True, exist_ok=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    conn = db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM cameras WHERE detect=1")]
    conn.close()
    log.info("Garage started. database=%s, %d camera(s) set to run detection", cfg["database"], len(rows))
    if rows:
        threading.Thread(target=runtime.get_reader, daemon=True).start()   # warm the models
        for r in rows:
            cams.start(r)
    yield
    cams.stop_all()
    log.info("Garage stopped")


app = FastAPI(title="Garage Plate Logger", lifespan=lifespan)
app.mount("/snapshots", StaticFiles(directory=SNAP), name="snapshots")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

QUIET_GETS = {"/api/cameras", "/api/dashboard", "/api/visits", "/api/review", "/api/status"}


@app.middleware("http")
async def access_log(request: Request, call_next):
    path, t = request.url.path, time.time()
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("unhandled error: %s %s", request.method, path)
        raise
    if path.startswith("/api/") and not path.endswith(".mjpg") and not (
            request.method == "GET" and path in QUIET_GETS):
        log.info("%s %s -> %s (%d ms)", request.method, path, resp.status_code, (time.time() - t) * 1000)
    return resp


# ----------------------------------------------------------------- helpers

def _exif_time(data: bytes) -> datetime | None:
    try:
        exif = Image.open(io.BytesIO(data))._getexif() or {}
        raw = exif.get(36867) or exif.get(306)
        if raw:
            return datetime.strptime(raw, "%Y:%m:%d %H:%M:%S").replace(tzinfo=TZ)
    except Exception:
        pass
    return None


def _prefix(d: dict) -> dict:
    for k in list(d):
        if k.endswith(("snapshot", "plate_crop", "snapshot_path", "plate_crop_path")) and d[k]:
            d[k] = f"/snapshots/{d[k]}"
    return d


def _rows(sql: str, args=()) -> list[dict]:
    conn = db()
    try:
        return [_prefix(dict(r)) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _local_day_utc(day: str, end: bool = False) -> str:
    d = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TZ)
    if end:
        d += timedelta(days=1)
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
def status():
    eng = "YOLOv9 plate detector + fast-plate-ocr" + (" + PaddleOCR" if cfg["anpr"]["use_paddle"] else "")
    return {"engine": eng, "timezone": cfg["timezone"]}


# ----------------------------------------------------------------- upload & test

@app.post("/api/upload")
def upload(direction: str = Form(...), timestamp: str = Form(""),
           vehicle_type: str = Form(""), files: list[UploadFile] = File(...)):
    """All files in one request are treated as ONE vehicle (different angles/frames)."""
    if direction not in ("entry", "exit"):
        raise HTTPException(400, "direction must be entry or exit")
    t0 = time.time()
    images, exif_ts = [], None
    for f in files:
        data = f.file.read()
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            log.warning("upload: %s is not a readable image", f.filename)
            raise HTTPException(400, f"{f.filename} is not a readable image")
        exif_ts = exif_ts or _exif_time(data)
        images.append((f.filename, img))

    ts = datetime.fromisoformat(timestamp).replace(tzinfo=TZ) if timestamp else (exif_ts or datetime.now(TZ))

    results, readings, best_idx, best_conf = [], [], 0, -1.0
    for i, (name, img) in enumerate(images):
        res = runtime.read_plate(img)
        results.append(res)
        log.info("upload %s: status=%s plate=%s conf=%s top=%s", name, res.status, res.plate or "-",
                 res.confidence, [(c["plate"], c["mode"], c["score"]) for c in res.candidates[:3]])
        if res.status != "not_found":
            readings.append((res.plate, res.confidence))
            if res.confidence > best_conf:
                best_idx, best_conf = i, res.confidence

    v = vote(readings, cfg["plate"]["min_confidence"])
    tag = v.plate or "UNREAD"
    snap = save_image(images[best_idx][1], ts, tag)
    crop_rel = save_image(results[best_idx].crop, ts, tag, "_plate") if results[best_idx].crop is not None else None

    per_image = []
    for n, ((name, img), res) in enumerate(zip(images, results)):
        dbg = save_image(annotate(img, res), ts, tag, f"_debug{n}")
        per_image.append({
            "file": name, "debug_image": f"/snapshots/{dbg}", "vehicle": res.status,
            "best": {"plate": res.plate, "conf": res.confidence, "status": res.status},
            "all_readings": [{"text": f"{c['raw']} [{c['mode']}]", "plate": c["plate"],
                              "conf": c["score"], "valid": bool(normalize(c["plate"]))}
                             for c in res.candidates][:12],
        })

    conn = db()
    try:
        rec = record_event(conn, direction=direction, ts=ts, plate=v.plate, confidence=v.confidence,
                           needs_review=v.needs_review, vehicle_type=vehicle_type or None,
                           snapshot_path=snap, plate_crop_path=crop_rel, source="upload",
                           cooldown_sec=cfg["plate"]["duplicate_cooldown_sec"])
    finally:
        conn.close()
    log.info("upload done: %d file(s) %s plate=%s conf=%s review=%s note=%s (%.1fs)", len(images),
             direction, v.plate, v.confidence, v.needs_review, rec["note"], time.time() - t0)
    return {"plate": v.plate, "confidence": v.confidence, "needs_review": v.needs_review,
            "direction": direction, "timestamp": ts.isoformat(), "vehicle_type": vehicle_type or None,
            "snapshot": f"/snapshots/{snap}", "plate_crop": f"/snapshots/{crop_rel}" if crop_rel else None,
            "record": rec, "images": per_image}


# ----------------------------------------------------------------- vehicles

def _visit_filter(q="", status="", source="", date_from="", date_to=""):
    sql, args = " WHERE 1=1", []
    if q:
        sql += " AND plate LIKE ?"; args.append(f"%{q.upper().replace(' ', '')}%")
    if status:
        sql += " AND status=?"; args.append(status)
    if source and source != "all":
        sql += " AND source=?"; args.append(source)
    if date_from:
        sql += " AND COALESCE(entry_time, exit_time) >= ?"; args.append(_local_day_utc(date_from))
    if date_to:
        sql += " AND COALESCE(entry_time, exit_time) < ?"; args.append(_local_day_utc(date_to, end=True))
    return sql, args


@app.get("/api/visits")
def visits(q: str = "", status: str = "", source: str = "", date_from: str = "",
           date_to: str = "", limit: int = 200):
    w, a = _visit_filter(q, status, source, date_from, date_to)
    return _rows(f"SELECT * FROM visits{w} ORDER BY COALESCE(entry_time, exit_time) DESC LIMIT ?", a + [limit])


@app.get("/api/visits.csv")
def visits_csv(q: str = "", status: str = "", source: str = "", date_from: str = "", date_to: str = ""):
    w, a = _visit_filter(q, status, source, date_from, date_to)
    rows = _rows(f"SELECT * FROM visits{w} ORDER BY COALESCE(entry_time, exit_time) DESC LIMIT 50000", a)
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow(["id", "plate", "vehicle_type", "entry_time_ist", "exit_time_ist", "duration_min",
                 "status", "needs_review", "source"])

    def ist(t):
        return datetime.fromisoformat(t).astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S") if t else ""
    for r in rows:
        dur = ""
        if r["entry_time"] and r["exit_time"]:
            dur = round((datetime.fromisoformat(r["exit_time"]) - datetime.fromisoformat(r["entry_time"])).total_seconds() / 60, 1)
        wr.writerow([r["id"], r["plate"] or "", r["vehicle_type"] or "", ist(r["entry_time"]),
                     ist(r["exit_time"]), dur, r["status"], r["needs_review"], r["source"]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=garage_vehicles.csv"})


@app.get("/api/visits/{visit_id}")
def visit_detail(visit_id: int):
    rows = _rows("SELECT * FROM visits WHERE id=?", (visit_id,))
    if not rows:
        raise HTTPException(404, "visit not found")
    return {"visit": rows[0], "events": _rows("SELECT * FROM events WHERE visit_id=? ORDER BY ts", (visit_id,))}


@app.get("/api/events")
def events(limit: int = 200):
    return _rows("SELECT * FROM events ORDER BY ts DESC LIMIT ?", (limit,))


@app.get("/api/review")
def review():
    return _rows("SELECT * FROM visits WHERE needs_review=1 ORDER BY id DESC LIMIT 200")


class Correction(BaseModel):
    plate: str


@app.patch("/api/visits/{visit_id}")
def correct(visit_id: int, body: Correction):
    r = clean_plate(body.plate)
    if not r.valid:
        raise HTTPException(422, f"'{body.plate}' is not a valid Indian plate")
    conn = db()
    try:
        if not conn.execute("SELECT 1 FROM visits WHERE id=?", (visit_id,)).fetchone():
            raise HTTPException(404, "visit not found")
        conn.execute("UPDATE visits SET plate=?, needs_review=0 WHERE id=?", (r.plate, visit_id))
        conn.execute("UPDATE events SET plate=?, needs_review=0 WHERE visit_id=?", (r.plate, visit_id))
        conn.commit()
    finally:
        conn.close()
    log.info("visit %s plate corrected manually -> %s", visit_id, r.plate)
    return {"id": visit_id, "plate": r.plate}


@app.delete("/api/test-data")
def clear_test_data():
    conn = db()
    try:
        conn.execute("DELETE FROM events WHERE source='upload'")
        n = conn.execute("DELETE FROM visits WHERE source='upload'").rowcount
        conn.commit()
    finally:
        conn.close()
    log.info("test data cleared (%d visits)", n)
    return {"deleted_visits": n}


# ----------------------------------------------------------------- dashboard

@app.get("/api/dashboard")
def dashboard(source: str = "all"):
    sc, sa = ("", []) if source in ("", "all") else (" AND source=?", [source])
    start = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = start.astimezone(timezone.utc).isoformat(timespec="seconds")

    inside = _rows(f"SELECT * FROM visits WHERE status='open'{sc} ORDER BY entry_time ASC", sa)
    today_ev = _rows(f"SELECT * FROM events WHERE ts>=?{sc} ORDER BY ts DESC", [start_utc] + sa)
    closed = _rows(f"SELECT entry_time, exit_time FROM visits WHERE status='closed' AND exit_time>=?{sc}",
                   [start_utc] + sa)
    durs = [(datetime.fromisoformat(r["exit_time"]) - datetime.fromisoformat(r["entry_time"])).total_seconds() / 60
            for r in closed if r["entry_time"]]
    hourly = [{"hour": h, "entry": 0, "exit": 0} for h in range(24)]
    for e in today_ev:
        h = datetime.fromisoformat(e["ts"]).astimezone(TZ).hour
        hourly[h][e["direction"]] += 1
    review_n = _rows(f"SELECT COUNT(*) n FROM visits WHERE needs_review=1{sc}", sa)[0]["n"]
    return {
        "inside_now": inside, "entries_today": sum(1 for e in today_ev if e["direction"] == "entry"),
        "exits_today": sum(1 for e in today_ev if e["direction"] == "exit"),
        "avg_minutes": round(sum(durs) / len(durs)) if durs else None,
        "needs_review": review_n, "hourly": hourly, "recent": today_ev[:10] or
        _rows(f"SELECT * FROM events WHERE 1=1{sc} ORDER BY ts DESC LIMIT 10", sa),
        "cameras": _camera_list(),
    }


# ----------------------------------------------------------------- cameras

class CamIn(BaseModel):
    name: str
    rtsp_url: str = ""
    direction: str = "entry"
    detect: bool = False


def _camera_list() -> list[dict]:
    conn = db()
    try:
        out = []
        for r in conn.execute("SELECT * FROM cameras ORDER BY id"):
            d = dict(r)
            d["url_masked"] = cams.mask_url(d.pop("rtsp_url"))
            d["detect"] = bool(d["detect"])
            d["runtime"] = cams.info(d["id"])
            out.append(d)
        return out
    finally:
        conn.close()


def _get_cam(conn, cam_id: int) -> dict:
    r = conn.execute("SELECT * FROM cameras WHERE id=?", (cam_id,)).fetchone()
    if not r:
        raise HTTPException(404, "camera not found")
    return dict(r)


def _check_cam(c: CamIn, url_required: bool):
    if not c.name.strip():
        raise HTTPException(422, "Name is required")
    if c.direction not in ("entry", "exit"):
        raise HTTPException(422, "Direction must be entry or exit")
    if (url_required or c.rtsp_url) and not cams.valid_source(c.rtsp_url):
        raise HTTPException(422, "Enter a stream URL like rtsp://user:pass@192.168.1.10:554/stream1 "
                                 "(or a webcam number such as 0)")


@app.get("/api/cameras")
def list_cameras():
    return _camera_list()


@app.post("/api/cameras")
def add_camera(c: CamIn):
    _check_cam(c, url_required=True)
    conn = db()
    try:
        cur = conn.execute("INSERT INTO cameras(name,rtsp_url,direction,detect,created) VALUES (?,?,?,?,?)",
                           (c.name.strip(), c.rtsp_url.strip(), c.direction, int(c.detect),
                            datetime.now(TZ).isoformat(timespec="seconds")))
        conn.commit()
        cam = _get_cam(conn, cur.lastrowid)
    finally:
        conn.close()
    log.info("camera added: id=%s name=%s url=%s direction=%s detect=%s", cam["id"], cam["name"],
             cams.mask_url(cam["rtsp_url"]), cam["direction"], c.detect)
    if c.detect:
        threading.Thread(target=runtime.get_reader, daemon=True).start()
        cams.start(cam)
    return {"id": cam["id"]}


@app.put("/api/cameras/{cam_id}")
def update_camera(cam_id: int, c: CamIn):
    _check_cam(c, url_required=False)
    conn = db()
    try:
        old = _get_cam(conn, cam_id)
        url = c.rtsp_url.strip() or old["rtsp_url"]     # blank = keep the stored URL (it is masked in the UI)
        conn.execute("UPDATE cameras SET name=?, rtsp_url=?, direction=?, detect=? WHERE id=?",
                     (c.name.strip(), url, c.direction, int(c.detect), cam_id))
        conn.commit()
        cam = _get_cam(conn, cam_id)
    finally:
        conn.close()
    log.info("camera updated: id=%s name=%s direction=%s detect=%s", cam_id, cam["name"], cam["direction"], c.detect)
    if c.detect:
        threading.Thread(target=runtime.get_reader, daemon=True).start()
        cams.start(cam)          # restart so URL/direction changes take effect
    else:
        cams.stop(cam_id)
    return {"ok": True}


@app.delete("/api/cameras/{cam_id}")
def delete_camera(cam_id: int):
    cams.stop(cam_id)
    conn = db()
    try:
        _get_cam(conn, cam_id)
        conn.execute("DELETE FROM cameras WHERE id=?", (cam_id,))
        conn.commit()
    finally:
        conn.close()
    log.info("camera deleted: id=%s", cam_id)
    return {"ok": True}


class CamTest(BaseModel):
    rtsp_url: str = ""
    camera_id: int | None = None


@app.post("/api/cameras/test")
def test_camera(body: CamTest):
    """Grab one frame so the user can confirm URL, login and picture before/after saving."""
    url = body.rtsp_url.strip()
    if not url and body.camera_id is not None:
        conn = db()
        try:
            url = _get_cam(conn, body.camera_id)["rtsp_url"]
        finally:
            conn.close()
    if not cams.valid_source(url):
        raise HTTPException(422, "Enter a stream URL like rtsp://user:pass@192.168.1.10:554/stream1")
    t0 = time.time()
    frame, err = cams.grab_frame(url)
    if frame is None:
        log.warning("camera test failed for %s: %s", cams.mask_url(url), err)
        return {"ok": False, "error": err}
    tmp = SNAP / "_tmp"
    tmp.mkdir(exist_ok=True)
    for old in tmp.glob("test_*.jpg"):
        if time.time() - old.stat().st_mtime > 3600:
            old.unlink(missing_ok=True)
    name = f"test_{int(time.time() * 1000)}.jpg"
    cv2.imwrite(str(tmp / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    h, w = frame.shape[:2]
    log.info("camera test ok for %s: %dx%d (%.1fs)", cams.mask_url(url), w, h, time.time() - t0)
    return {"ok": True, "image": f"/snapshots/_tmp/{name}", "width": w, "height": h}


@app.get("/api/cameras/{cam_id}/stream.mjpg")
async def camera_stream(cam_id: int, request: Request):
    if cam_id not in cams.WORKERS:
        raise HTTPException(409, "Turn on 'Run detection' for this camera to see the live preview")

    async def gen():
        last = None
        while not await request.is_disconnected():
            frame = cams.latest_frame(cam_id)
            if frame is not None and frame is not last:
                last = frame
                h, w = frame.shape[:2]
                if w > 960:
                    frame = cv2.resize(frame, (960, int(h * 960 / w)))
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n"
            await asyncio.sleep(0.4)
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")
