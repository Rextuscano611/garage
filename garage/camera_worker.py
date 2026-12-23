"""RTSP camera workers.

Per camera: a capture thread watches the stream for motion and collects a "burst" of
frames while something moves; a processing thread runs the plate engine on the burst,
votes across its frames and records one entry/exit event. Cameras reconnect on their own.
"""
import logging
import os
import queue
import re
import threading
import time
from collections import deque
from datetime import datetime

import cv2

from . import runtime
from .snapshots import save_image
from .visits import record_event
from .voting import vote

log = logging.getLogger("garage.cam")
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

DEFAULTS = dict(analysis_interval=0.25, motion_ratio=0.015, quiet_seconds=2.5,
                max_burst_seconds=20.0, sample_interval=0.8, max_frames=10)


def mask_url(url: str) -> str:
    return re.sub(r"(//[^:/@\s]+:)[^@\s]*@", r"\1***@", url or "")


def valid_source(url: str) -> bool:
    url = (url or "").strip()
    return bool(re.match(r"^(rtsps?|https?)://\S+$", url)) or url.isdigit()


def open_capture(src: str):
    src = str(src).strip()
    try:
        if src.isdigit():
            idx = int(src)
            return cv2.VideoCapture(idx, cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(idx)
        try:
            return cv2.VideoCapture(src, cv2.CAP_FFMPEG,
                                    [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000])
        except TypeError:
            return cv2.VideoCapture(src)
    except Exception:
        log.exception("open_capture failed for %s", mask_url(src))
        return None


def grab_frame(src: str, timeout: float = 15.0):
    """Open the source, return (frame, error). Bounded in time."""
    out = {}

    def run():
        cap = open_capture(src)
        try:
            if cap is None or not cap.isOpened():
                out["err"] = "could not open the stream (check URL, login, network)"
                return
            frame = None
            for _ in range(5):          # skip the first frames, they are often grey/partial
                ok, f = cap.read()
                if ok:
                    frame = f
            if frame is None:
                out["err"] = "stream opened but no frames were received"
            else:
                out["frame"] = frame
        finally:
            if cap is not None:
                cap.release()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return None, f"timed out after {timeout:.0f}s"
    return out.get("frame"), out.get("err")


class CameraWorker:
    def __init__(self, cam: dict):
        self.cam = dict(cam)
        self.id = cam["id"]
        self.tune = {**DEFAULTS, **(runtime.cfg.get("cameras") or {})}
        self.status = "starting"
        self.message = ""
        self.latest = None
        self.last_frame_ts: float | None = None
        self.stats = dict(frames=0, bursts=0, events=0, last_event=None, last_result="")
        self._stop = threading.Event()
        self._q: queue.Queue = queue.Queue(maxsize=3)
        self._bg = None
        self._warm = 0
        self._threads = [threading.Thread(target=self._capture_loop, name=f"cam{self.id}-cap", daemon=True),
                         threading.Thread(target=self._process_loop, name=f"cam{self.id}-ocr", daemon=True)]

    def start(self):
        log.info("camera %s '%s' starting (%s, direction=%s)", self.id, self.cam["name"],
                 mask_url(self.cam["rtsp_url"]), self.cam["direction"])
        for t in self._threads:
            t.start()

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)
        self.status = "stopped"
        log.info("camera %s '%s' stopped", self.id, self.cam["name"])

    def info(self) -> dict:
        age = None if self.last_frame_ts is None else round(time.time() - self.last_frame_ts, 1)
        return dict(status=self.status, message=self.message, last_frame_age=age, **self.stats)

    # ---------------- capture ----------------

    def _capture_loop(self):
        backoff = 2.0
        while not self._stop.is_set():
            self.status, self.message = "connecting", ""
            cap = open_capture(self.cam["rtsp_url"])
            if cap is None or not cap.isOpened():
                self.status, self.message = "reconnecting", "cannot open stream"
                log.warning("camera %s: cannot open stream, retry in %.0fs", self.id, backoff)
                if cap is not None:
                    cap.release()
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 30)
                continue
            backoff = 2.0
            self.status, self.message = "online", ""
            log.info("camera %s: connected", self.id)
            try:
                self._watch(cap)
            except Exception:
                log.exception("camera %s: capture loop error", self.id)
            finally:
                cap.release()
            if not self._stop.is_set():
                self.status, self.message = "reconnecting", "stream lost"
                log.warning("camera %s: stream lost, reconnecting", self.id)
                self._stop.wait(2)

    def _motion(self, frame) -> float:
        h, w = frame.shape[:2]
        small = cv2.resize(frame, (320, max(1, int(h * 320 / w))))
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (15, 15), 0)
        if self._bg is None or self._bg.shape != gray.shape:
            self._bg = gray.astype("float32")
            self._warm = 0
            return 0.0
        diff = cv2.absdiff(gray, cv2.convertScaleAbs(self._bg))
        ratio = cv2.countNonZero(cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)[1]) / diff.size
        cv2.accumulateWeighted(gray, self._bg, 0.05)
        self._warm += 1
        return 0.0 if self._warm < 8 else ratio

    def _watch(self, cap):
        t = self.tune
        fails, last_proc, last_motion = 0, 0.0, 0.0
        burst, burst_start, last_sample = None, 0.0, 0.0
        self._bg = None
        while not self._stop.is_set():
            if not cap.grab():                 # grab() drains the buffer cheaply
                fails += 1
                if fails > 30:
                    return
                time.sleep(0.05)
                continue
            fails = 0
            now = time.time()
            if now - last_proc < t["analysis_interval"]:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                continue
            last_proc = now
            self.latest, self.last_frame_ts = frame, now
            self.stats["frames"] += 1
            ratio = self._motion(frame)

            if ratio >= t["motion_ratio"]:
                last_motion = now
                if burst is None:
                    burst, burst_start, last_sample = deque(maxlen=int(t["max_frames"])), now, 0.0
                    log.info("camera %s: motion started (%.1f%% of frame)", self.id, ratio * 100)
                if now - last_sample >= t["sample_interval"]:
                    burst.append((datetime.now(runtime.TZ), frame.copy()))
                    last_sample = now
            if burst is not None and (now - last_motion >= t["quiet_seconds"]
                                      or now - burst_start >= t["max_burst_seconds"]):
                self._submit(list(burst))
                burst = None

    def _submit(self, frames):
        self.stats["bursts"] += 1
        log.info("camera %s: motion ended, %d frame(s) queued for reading", self.id, len(frames))
        if not frames:
            return
        try:
            self._q.put_nowait(frames)
        except queue.Full:
            log.warning("camera %s: processing is behind, dropping this burst", self.id)

    # ---------------- processing ----------------

    def _process_loop(self):
        while not self._stop.is_set():
            try:
                frames = self._q.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self._handle(frames)
            except Exception:
                log.exception("camera %s: error while reading burst", self.id)
                self.stats["last_result"] = "error (see logs)"

    def _handle(self, frames):
        t0 = time.time()
        results, readings, best_i, best_c = [], [], 0, -1.0
        for i, (ts, img) in enumerate(frames):
            res = runtime.read_plate(img)
            results.append(res)
            log.debug("camera %s frame %d: %s %s %.2f top=%s", self.id, i, res.status, res.plate,
                      res.confidence, [(c["plate"], c["score"]) for c in res.candidates[:3]])
            if res.status != "not_found":
                readings.append((res.plate, res.confidence))
                if res.confidence > best_c:
                    best_i, best_c = i, res.confidence
        if not readings:
            msg = f"motion, no plate found in {len(frames)} frame(s)"
            log.info("camera %s: %s (%.1fs)", self.id, msg, time.time() - t0)
            self.stats["last_result"] = msg
            return

        v = vote(readings, runtime.cfg["plate"]["min_confidence"])
        ts, img = frames[best_i]
        tag = v.plate or "UNREAD"
        snap = save_image(img, ts, tag, f"_cam{self.id}")
        crop = None
        if results[best_i].crop is not None:
            crop = save_image(results[best_i].crop, ts, tag, f"_cam{self.id}_plate")
        conn = runtime.db()
        try:
            rec = record_event(conn, direction=self.cam["direction"], ts=ts, plate=v.plate,
                               confidence=v.confidence, needs_review=v.needs_review,
                               snapshot_path=snap, plate_crop_path=crop, source="camera",
                               camera_id=str(self.id),
                               cooldown_sec=runtime.cfg["plate"]["duplicate_cooldown_sec"])
        finally:
            conn.close()
        self.stats["events"] += 1
        self.stats["last_event"] = f"{self.cam['direction']} {v.plate or 'UNREAD'}"
        self.stats["last_result"] = f"{self.cam['direction']} {v.plate or 'UNREAD'} ({rec['note']})"
        log.info("camera %s: %s plate=%s conf=%.2f review=%s note=%s (%d frames, %.1fs)", self.id,
                 self.cam["direction"], v.plate, v.confidence, v.needs_review, rec["note"],
                 len(frames), time.time() - t0)


# ---------------- manager ----------------

WORKERS: dict[int, CameraWorker] = {}
_lock = threading.Lock()


def start(cam: dict):
    with _lock:
        old = WORKERS.pop(cam["id"], None)
    if old:
        old.stop()
    w = CameraWorker(cam)
    w.start()
    with _lock:
        WORKERS[cam["id"]] = w


def stop(cam_id: int):
    with _lock:
        w = WORKERS.pop(cam_id, None)
    if w:
        w.stop()


def stop_all():
    for cid in list(WORKERS):
        stop(cid)


def info(cam_id: int) -> dict:
    w = WORKERS.get(cam_id)
    if w:
        return w.info()
    return dict(status="stopped", message="", last_frame_age=None, frames=0, bursts=0, events=0,
                last_event=None, last_result="")


def latest_frame(cam_id: int):
    w = WORKERS.get(cam_id)
    return None if w is None else w.latest
