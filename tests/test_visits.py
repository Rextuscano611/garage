from datetime import datetime, timedelta, timezone

from garage.storage import connect
from garage.visits import record_event

T0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


def db():
    return connect(":memory:")


def test_entry_then_exit_closes_visit():
    c = db()
    record_event(c, direction="entry", ts=T0, plate="MH12AB1234", confidence=0.9)
    r = record_event(c, direction="exit", ts=T0 + timedelta(hours=2), plate="MH12AB1234", confidence=0.9)
    v = c.execute("SELECT * FROM visits WHERE id=?", (r["visit_id"],)).fetchone()
    assert v["status"] == "closed" and v["exit_time"] and v["entry_time"]


def test_exit_without_entry_is_orphan():
    c = db()
    r = record_event(c, direction="exit", ts=T0, plate="MH12AB1234")
    assert r["note"] == "exit_without_entry"
    assert c.execute("SELECT status, needs_review FROM visits").fetchone()["needs_review"] == 1


def test_double_entry_marks_previous_stale():
    c = db()
    record_event(c, direction="entry", ts=T0, plate="MH12AB1234")
    r = record_event(c, direction="entry", ts=T0 + timedelta(hours=1), plate="MH12AB1234")
    assert r["note"] == "previous_visit_marked_stale"
    statuses = [x["status"] for x in c.execute("SELECT status FROM visits ORDER BY id")]
    assert statuses == ["stale", "open"]


def test_duplicate_within_cooldown_ignored():
    c = db()
    record_event(c, direction="entry", ts=T0, plate="MH12AB1234")
    r = record_event(c, direction="entry", ts=T0 + timedelta(seconds=30), plate="MH12AB1234")
    assert r["note"] == "duplicate_ignored"
    assert c.execute("SELECT COUNT(*) n FROM visits").fetchone()["n"] == 1


def test_unreadable_plate_flagged_for_review():
    c = db()
    record_event(c, direction="entry", ts=T0, plate=None)
    assert c.execute("SELECT needs_review FROM visits").fetchone()["needs_review"] == 1
