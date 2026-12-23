import numpy as np

from garage.plate_tracks import Tracker

IMG = np.zeros((100, 100, 3), np.uint8)


def box(x, y=40, w=40, h=15):
    return (x, y, x + w, y + h)


def test_moving_plate_stays_one_track_and_keeps_best_sightings():
    tr = Tracker(keep=3)
    for i, x in enumerate(range(0, 100, 10)):
        tr.update(i, i * 0.2, None, IMG, [(box(x), 1.0 + (i == 4) * 5 + i * 0.01)])
    assert len(tr.tracks) == 1 and tr.tracks[0].n == 10
    assert len(tr.tracks[0].top) == 3 and tr.tracks[0].top[0].idx == 4      # best sighting first


def test_two_plates_make_two_tracks():
    tr = Tracker()
    for i in range(5):
        tr.update(i, i * 0.2, None, IMG, [(box(5 + i * 3, y=10), 1.0), (box(5 + i * 3, y=70), 1.0)])
    assert len(tr.tracks) == 2 and all(t.n == 5 for t in tr.tracks)


def test_long_disappearance_starts_a_new_track():
    tr = Tracker(max_gap=3)
    tr.update(0, 0, None, IMG, [(box(10), 1.0)])
    tr.update(1, 0.2, None, IMG, [(box(12), 1.0)])
    tr.update(9, 1.8, None, IMG, [(box(14), 1.0)])
    assert len(tr.tracks) == 2


def test_far_jump_is_a_different_vehicle():
    tr = Tracker(max_jump=4.0)
    tr.update(0, 0, None, IMG, [(box(0, w=10), 1.0)])
    tr.update(1, 0.2, None, IMG, [(box(80, w=10), 1.0)])
    assert len(tr.tracks) == 2
