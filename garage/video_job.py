"""Process an uploaded video in the background: find every plate, track each vehicle, read, record."""
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta

import cv2

from . import multi, runtime

log = logging.getLogger("garage.video")
JOBS: dict[str, dict] = {}
DEFAULTS = dict(sample_fps=5, max_seconds=180)


def start_job(path: str, name: str, direction: str, ts: datetime, vehicle_type: str | None) -> str:
    jid = uuid.uuid4().hex[:10]
    JOBS[jid] = dict(id=jid, status="running", stage="Opening video", done=0, total=0, result=None,
                     error=None, name=name)
    threading.Thread(target=_run, args=(jid, path, name, direction, ts, vehicle_type), daemon=True).start()
    return jid


def _frames(cap, fps, step, limit, base_ts, stats):
    i = 0
    while i < limit:
        if not cap.grab():
            break
        if i % step == 0:
            ok, img = cap.retrieve()
            if ok:
                sec = i / fps
                yield i // step, sec, base_ts + timedelta(seconds=sec), img
        i += 1
    stats["seconds"] = round(i / fps, 1)


def _run(jid, path, name, direction, ts, vehicle_type):
    job, t0 = JOBS[jid], time.time()
    cfg = {**DEFAULTS, **(runtime.cfg.get("video") or {})}
    try:
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            raise ValueError("Could not open this video file. Try MP4 (H.264) or AVI.")
        fps = cap.get(cv2.CAP_PROP_FPS)
        fps = fps if 1 <= fps <= 240 else 25.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        step = max(1, round(fps / cfg["sample_fps"]))
        limit = int(cfg["max_seconds"] * fps)
        if total:
            limit = min(limit, total)
        job["total"] = max(1, limit // step)
        job["stage"] = "Scanning frames for plates"
        log.info("video job %s: %s fps=%.1f frames=%s step=%d", jid, name, fps, total or "?", step)

        stats = {}
        tracks, timeline = multi.scan(_frames(cap, fps, step, limit, ts, stats),
                                      progress=lambda n: job.__setitem__("done", n))
        cap.release()
        meta = dict(timeline=timeline, frames_scanned=len(timeline), duration=stats.get("seconds"))
        log.info("video job %s: scanned %d frames in %.1fs, plate visible in %d, %d raw track(s)", jid,
                 len(timeline), time.time() - t0, sum(1 for x in timeline if x["n"]), len(tracks))

        job["stage"] = "Reading each vehicle's best frames"
        vehicles = multi.read_vehicles(tracks, direction=direction, vehicle_type=vehicle_type, source="upload",
                                       suffix="_video", record_unreadable=True, debug_images=True,
                                       where=f"video {jid}", offset_base=ts)
        message = None if vehicles else ("No number plate was visible long enough to read. Check that the plate "
                                         "is large and sharp enough in the video.")
        job["result"] = dict(vehicles=vehicles, message=message, **meta)
        job["status"] = "done"
        log.info("video job %s finished in %.1fs: %d vehicle(s) %s", jid, time.time() - t0, len(vehicles),
                 [v["plate"] for v in vehicles])
    except Exception as e:
        log.exception("video job %s failed", jid)
        job["status"], job["error"] = "error", str(e)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
