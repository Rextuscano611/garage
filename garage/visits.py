"""Entry/exit matching: turns events into visits."""
import sqlite3
from datetime import datetime, timezone


def to_utc_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return ts.astimezone(timezone.utc).isoformat(timespec="seconds")


def record_event(conn: sqlite3.Connection, *, direction: str, ts: datetime,
                 plate: str | None, confidence: float = 0.0, needs_review: bool = False,
                 vehicle_type: str | None = None, snapshot_path: str | None = None,
                 plate_crop_path: str | None = None, source: str = "camera",
                 camera_id: str | None = None, cooldown_sec: int = 300) -> dict:
    """Store an event and update visits. Returns {'event_id','visit_id','note'}."""
    t = to_utc_iso(ts)
    note = "ok"

    # duplicate suppression (same plate + direction within cooldown)
    if plate:
        row = conn.execute(
            "SELECT id, ts FROM events WHERE plate=? AND direction=? AND source=? "
            "ORDER BY ts DESC LIMIT 1", (plate, direction, source)).fetchone()
        if row:
            gap = abs((datetime.fromisoformat(t) - datetime.fromisoformat(row["ts"])).total_seconds())
            if gap < cooldown_sec:
                return {"event_id": row["id"], "visit_id": None, "note": "duplicate_ignored"}

    visit_id = None
    if direction == "entry":
        if plate:
            stale = conn.execute("SELECT id FROM visits WHERE plate=? AND status='open' AND source=?",
                                 (plate, source)).fetchall()
            for s in stale:  # earlier visit never got an exit
                conn.execute("UPDATE visits SET status='stale', needs_review=1 WHERE id=?", (s["id"],))
                note = "previous_visit_marked_stale"
        cur = conn.execute(
            "INSERT INTO visits(plate,confidence,needs_review,vehicle_type,status,entry_time,"
            "entry_snapshot,entry_plate_crop,source) VALUES (?,?,?,?,'open',?,?,?,?)",
            (plate, confidence, int(needs_review or not plate), vehicle_type, t,
             snapshot_path, plate_crop_path, source))
        visit_id = cur.lastrowid
    else:  # exit
        row = None
        if plate:
            row = conn.execute(
                "SELECT id FROM visits WHERE plate=? AND status='open' AND source=? "
                "ORDER BY entry_time DESC LIMIT 1", (plate, source)).fetchone()
        if row:
            visit_id = row["id"]
            conn.execute("UPDATE visits SET status='closed', exit_time=?, exit_snapshot=?, "
                         "exit_plate_crop=? WHERE id=?",
                         (t, snapshot_path, plate_crop_path, visit_id))
        else:  # no matching entry (or unreadable plate): keep it, flag it
            cur = conn.execute(
                "INSERT INTO visits(plate,confidence,needs_review,vehicle_type,status,exit_time,"
                "exit_snapshot,exit_plate_crop,source) VALUES (?,?,1,?,'orphan_exit',?,?,?,?)",
                (plate, confidence, vehicle_type, t, snapshot_path, plate_crop_path, source))
            visit_id = cur.lastrowid
            note = "exit_without_entry"

    cur = conn.execute(
        "INSERT INTO events(ts,direction,plate,confidence,needs_review,vehicle_type,snapshot_path,"
        "plate_crop_path,source,camera_id,visit_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (t, direction, plate, confidence, int(needs_review or not plate), vehicle_type,
         snapshot_path, plate_crop_path, source, camera_id, visit_id))
    conn.commit()
    return {"event_id": cur.lastrowid, "visit_id": visit_id, "note": note}
