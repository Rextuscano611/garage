"""Read plates from frames of ONE vehicle, vote, save snapshots, record the event.

Shared by photo upload, video upload and the live camera workers.
A frame is (datetime, bgr image) or (datetime, bgr image, region), where region = (x1,y1,x2,y2)
limits the read to the area around one plate (used when several vehicles share a frame).
"""
import logging
import time
from dataclasses import dataclass, replace
from datetime import datetime

from . import runtime
from .anpr.plate_format import normalize
from .snapshots import annotate, save_image
from .visits import record_event
from .voting import vote

log = logging.getLogger("garage.read")


@dataclass
class ReadSet:
    frames: list          # [(ts, img, region|None)]
    results: list         # PlateResult per frame
    labels: list          # caption per frame

    def readings(self) -> list[tuple[str, float]]:
        return [(r.plate, r.confidence) for r in self.results if r.status != "not_found"]

    def best_index(self) -> int:
        best, best_c = 0, -1.0
        for i, r in enumerate(self.results):
            if r.status != "not_found" and r.confidence > best_c:
                best, best_c = i, r.confidence
        return best


def read_one(img, region=None):
    if region is None:
        return runtime.read_plate(img)
    x1, y1, x2, y2 = region
    res = runtime.read_plate(img[y1:y2, x1:x2])
    if res.box:
        res = replace(res, box=(res.box[0] + x1, res.box[1] + y1, res.box[2] + x1, res.box[3] + y1))
    return res


def read_set(frames, labels=None, where="") -> ReadSet:
    frames = [(f[0], f[1], f[2] if len(f) > 2 else None) for f in frames]
    labels = labels or [f"frame {i + 1}" for i in range(len(frames))]
    results = []
    for i, (_, img, region) in enumerate(frames):
        res = read_one(img, region)
        results.append(res)
        log.info("%s frame %d/%d: status=%s plate=%s conf=%s top=%s", where, i + 1, len(frames), res.status,
                 res.plate or "-", res.confidence, [(c["plate"], c["mode"], c["score"]) for c in res.candidates[:3]])
    return ReadSet(frames, results, labels)


def merge_sets(sets: list[ReadSet]) -> ReadSet:
    return ReadSet([f for s in sets for f in s.frames], [r for s in sets for r in s.results],
                   [l for s in sets for l in s.labels])


def finish(rs: ReadSet, *, direction: str, event_ts: datetime | None, vehicle_type: str | None, source: str,
           camera_id: str | None = None, suffix: str = "", record_unreadable: bool = True,
           debug_images: bool = True, where: str = "") -> dict:
    readings = rs.readings()
    if not readings and not record_unreadable:
        log.info("%s: no plate read in %d frame(s)", where, len(rs.frames))
        return {"recorded": False, "plate": None, "images": []}

    v = vote(readings, runtime.cfg["plate"]["min_confidence"])
    bi = rs.best_index()
    ts = event_ts or rs.frames[bi][0]
    tag = v.plate or "UNREAD"
    snap = save_image(annotate(rs.frames[bi][1], rs.results[bi]) if rs.frames[bi][2] else rs.frames[bi][1],
                      ts, tag, suffix)
    crop = save_image(rs.results[bi].crop, ts, tag, suffix + "_plate") if rs.results[bi].crop is not None else None

    images = []
    if debug_images:
        for n, ((_, img, _r), res) in enumerate(zip(rs.frames, rs.results)):
            dbg = save_image(annotate(img, res), ts, tag, f"{suffix}_debug{n}")
            images.append({
                "file": rs.labels[n], "debug_image": f"/snapshots/{dbg}", "vehicle": res.status,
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
    log.info("%s: %s plate=%s conf=%.2f review=%s note=%s (%d frame(s))", where, direction, v.plate,
             v.confidence, v.needs_review, rec["note"], len(rs.frames))
    return {"recorded": True, "plate": v.plate, "confidence": v.confidence, "needs_review": v.needs_review,
            "direction": direction, "timestamp": ts.isoformat(), "vehicle_type": vehicle_type or None,
            "snapshot": f"/snapshots/{snap}", "plate_crop": f"/snapshots/{crop}" if crop else None,
            "record": rec, "images": images}


def read_and_record(frames, *, labels=None, where="", **kw) -> dict:
    t0 = time.time()
    res = finish(read_set(frames, labels, where), where=where, **kw)
    log.debug("%s took %.1fs", where, time.time() - t0)
    return res
