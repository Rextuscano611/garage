"""Several vehicles in one video / motion burst: find, track, read and record each one."""
import logging
from datetime import timedelta

import cv2

from . import frame_select as fs
from . import readout, runtime
from .plate_tracks import Tracker
from .voting import vote

log = logging.getLogger("garage.multi")
DEFAULTS = dict(min_box_conf=0.3, min_track_frames=2, frames_per_vehicle=4, max_gap_frames=3, max_jump=4.0)


def tune() -> dict:
    return {**DEFAULTS, **(runtime.cfg.get("tracking") or {})}


def fmt_time(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def region_for(img, box, min_w=240, min_h=100):
    """Area around ONE plate: enough context for the detector to find it again, tight enough that a
    neighbouring vehicle's plate is unlikely to be inside it."""
    h, w = img.shape[:2]
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    rw, rh = max(min_w, 3.5 * (x2 - x1)), max(min_h, 3 * (y2 - y1))
    return (max(0, int(cx - rw / 2)), max(0, int(cy - rh / 2)), min(w, int(cx + rw / 2)), min(h, int(cy + rh / 2)))


def scan(frames, progress=None):
    """frames: iterable of (idx, t_seconds, datetime, bgr image). Returns (tracks, timeline)."""
    t = tune()
    tracker = Tracker(int(t["max_gap_frames"]), float(t["max_jump"]), int(t["frames_per_vehicle"]))
    timeline = []
    for idx, sec, ts, img in frames:
        dets = []
        for b in runtime.locate_plates(img):
            if b.score < t["min_box_conf"]:
                continue
            sc = fs.box_score(img, (b.x1, b.y1, b.x2, b.y2), b.score)
            if sc > 0:
                dets.append(((b.x1, b.y1, b.x2, b.y2), sc))
        tracker.update(idx, sec, ts, img, dets)
        timeline.append({"t": round(sec, 2), "n": len(dets), "score": round(max((s for _, s in dets), default=0.0), 2)})
        if progress:
            progress(len(timeline))
    return tracker.tracks, timeline


def read_vehicles(tracks, *, direction, vehicle_type, source, camera_id=None, suffix="",
                  record_unreadable=True, debug_images=True, where="", offset_base=None) -> list[dict]:
    """Read the best sightings of each track, merge tracks that read the same plate, record one event each.

    offset_base: if given (a datetime), a vehicle's event time is offset_base + its first_t seconds
    (video uploads); otherwise it is the time of its first sighting.
    """
    t = tune()
    min_conf = runtime.cfg["plate"]["min_confidence"]
    tracks = [tr for tr in tracks if tr.n >= t["min_track_frames"]]
    log.info("%s: %d vehicle track(s) with enough sightings", where, len(tracks))
    groups: dict[str, list] = {}
    for tr in tracks:
        frames, labels = [], []
        for ob in sorted(tr.top, key=lambda o: o.t):
            img = cv2.imdecode(ob.jpeg, cv2.IMREAD_COLOR)
            ts = offset_base + timedelta(seconds=ob.t) if offset_base else ob.ts
            frames.append((ts, img, region_for(img, ob.box)))
            labels.append(f"{fmt_time(ob.t)} · vehicle {tr.id}")
        rs = readout.read_set(frames, labels, where=f"{where} vehicle {tr.id}")
        plate = vote(rs.readings(), min_conf).plate
        groups.setdefault(plate or f"_unread{tr.id}", []).append((tr, rs))

    results = []
    for members in groups.values():
        trs = [m[0] for m in members]
        merged = readout.merge_sets([m[1] for m in members])
        first_t = min(tr.first_t for tr in trs)
        ev_ts = offset_base + timedelta(seconds=first_t) if offset_base else min(tr.first_ts for tr in trs)
        res = readout.finish(merged, direction=direction, event_ts=ev_ts, vehicle_type=vehicle_type, source=source,
                             camera_id=camera_id, suffix=f"{suffix}_v{trs[0].id}", record_unreadable=record_unreadable,
                             debug_images=debug_images, where=where)
        if res.get("recorded"):
            res.update(t_first=round(first_t, 1), t_last=round(max(tr.last_t for tr in trs), 1),
                       frames_seen=sum(tr.n for tr in trs), seen_label=f"{fmt_time(first_t)}–{fmt_time(max(tr.last_t for tr in trs))}")
            results.append(res)
    results.sort(key=lambda r: r["t_first"])
    return results
