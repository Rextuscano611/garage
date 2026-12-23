"""Process an uploaded video in the background: scan frames cheaply, read the best ones, record."""
import logging
import os
import threading
import time
import uuid
from datetime import datetime

import cv2

from . import frame_select as fs
from . import runtime
from .readout import read_and_record

log = logging.getLogger("garage.video")
JOBS: dict[str, dict] = {}
DEFAULTS = dict(sample_fps=5, max_seconds=180, read_frames=8)


def start_job(path: str, name: str, direction: str, ts: datetime, vehicle_type: str | None) -> str:
    jid = uuid.uuid4().hex[:10]
    JOBS[jid] = dict(id=jid, status="running", stage="Opening video", done=0, total=0, result=None,
                     error=None, name=name)
    threading.Thread(target=_run, args=(jid, path, name, direction, ts, vehicle_type), daemon=True).start()
    return jid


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

        scored, i = [], 0       # (seconds, score, jpeg or None)
        while i < limit:
            if not cap.grab():
                break
            if i % step == 0:
                ok, img = cap.retrieve()
                if ok:
                    sc = fs.frame_score(runtime.locate_plate, img)
                    jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 93])[1] if sc > 0 else None
                    scored.append((i / fps, sc, jpg))
                    job["done"] = len(scored)
            i += 1
        cap.release()

        timeline = [{"t": round(t, 2), "score": round(s, 2)} for t, s, _ in scored]
        idx = fs.top_k([s for _, s, _ in scored], int(cfg["read_frames"]), min_gap=1)
        meta = dict(timeline=timeline, frames_scanned=len(scored), duration=round(i / fps, 1))
        if not idx:
            log.info("video job %s: no plate visible in %d scanned frames", jid, len(scored))
            job["result"] = dict(plate=None, recorded=False, images=[], message="No number plate was visible in any "
                                 "frame of this video. Check that the plate is large and sharp enough.", **meta)
            job["status"] = "done"
            return

        job["stage"] = f"Reading the {len(idx)} best frames"
        frames, labels = [], []
        for k in idx:
            t, _, jpg = scored[k]
            frames.append((ts, cv2.imdecode(jpg, cv2.IMREAD_COLOR)))
            labels.append(f"{int(t // 60)}:{t % 60:04.1f}")
        res = read_and_record(frames, direction=direction, event_ts=ts, vehicle_type=vehicle_type, source="upload",
                              suffix="_video", labels=labels, record_unreadable=True, where=f"video {jid}")
        res.update(meta)
        res["picked"] = labels
        job["result"] = res
        job["status"] = "done"
        log.info("video job %s finished in %.1fs", jid, time.time() - t0)
    except Exception as e:
        log.exception("video job %s failed", jid)
        job["status"], job["error"] = "error", str(e)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
