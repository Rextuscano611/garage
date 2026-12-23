"""Read plates from a set of frames of ONE vehicle, vote, save snapshots, record the event.

Shared by photo upload, video upload and the live camera workers.
"""
import logging
import time
from datetime import datetime

from . import runtime
from .snapshots import annotate, save_image
from .anpr.plate_format import normalize
from .visits import record_event
from .voting import vote

log = logging.getLogger("garage.read")


def read_and_record(frames, *, direction: str, event_ts: datetime | None, vehicle_type: str | None,
                    source: str, camera_id: str | None = None, suffix: str = "",
                    labels: list[str] | None = None, record_unreadable: bool = True,
                    debug_images: bool = True, where: str = "") -> dict:
    """frames: [(datetime, bgr ndarray), ...]. Returns a result dict (also when nothing was read)."""
    t0 = time.time()
    results, readings, best_i, best_c = [], [], 0, -1.0
    for i, (_, img) in enumerate(frames):
        res = runtime.read_plate(img)
        results.append(res)
        log.info("%s frame %d/%d: status=%s plate=%s conf=%s top=%s", where, i + 1, len(frames), res.status,
                 res.plate or "-", res.confidence, [(c["plate"], c["mode"], c["score"]) for c in res.candidates[:3]])
        if res.status != "not_found":
            readings.append((res.plate, res.confidence))
            if res.confidence > best_c:
                best_i, best_c = i, res.confidence

    if not readings and not record_unreadable:
        log.info("%s: no plate read in %d frame(s) (%.1fs)", where, len(frames), time.time() - t0)
        return {"recorded": False, "plate": None, "images": []}

    v = vote(readings, runtime.cfg["plate"]["min_confidence"])
    ts = event_ts or frames[best_i][0]
    tag = v.plate or "UNREAD"
    snap = save_image(frames[best_i][1], ts, tag, suffix)
    crop = save_image(results[best_i].crop, ts, tag, suffix + "_plate") if results[best_i].crop is not None else None

    images = []
    if debug_images:
        for n, ((_, img), res) in enumerate(zip(frames, results)):
            dbg = save_image(annotate(img, res), ts, tag, f"{suffix}_debug{n}")
            images.append({
                "file": labels[n] if labels else f"frame {n + 1}", "debug_image": f"/snapshots/{dbg}",
                "vehicle": res.status,
                "best": {"plate": res.plate, "conf": res.confidence, "status": res.status},
                "all_readings": [{"text": f"{c['raw']} [{c['mode']}]", "plate": c["plate"], "conf": c["score"],
                                  "valid": bool(normalize(c["plate"]))} for c in res.candidates][:12],
            })

    conn = runtime.db()
    try:
        rec = record_event(conn, direction=direction, ts=ts, plate=v.plate, confidence=v.confidence,
                           needs_review=v.needs_review, vehicle_type=vehicle_type or None, snapshot_path=snap,
                           plate_crop_path=crop, source=source, camera_id=camera_id,
                           cooldown_sec=runtime.cfg["plate"]["duplicate_cooldown_sec"])
    finally:
        conn.close()
    log.info("%s: %s plate=%s conf=%.2f review=%s note=%s (%d frame(s), %.1fs)", where, direction, v.plate,
             v.confidence, v.needs_review, rec["note"], len(frames), time.time() - t0)
    return {"recorded": True, "plate": v.plate, "confidence": v.confidence, "needs_review": v.needs_review,
            "direction": direction, "timestamp": ts.isoformat(), "vehicle_type": vehicle_type or None,
            "snapshot": f"/snapshots/{snap}", "plate_crop": f"/snapshots/{crop}" if crop else None,
            "record": rec, "images": images}
