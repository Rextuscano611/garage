import numpy as np

from garage import frame_select as fs
from garage.anpr.engine import Box


def test_top_k_picks_best_and_skips_neighbours():
    scores = [0, 5, 9, 8, 0, 1, 7, 0]
    assert fs.top_k(scores, 3, min_gap=1) == [2, 6]          # 3 and 1 are neighbours of 2, 5 of 6
    assert fs.top_k(scores, 3, min_gap=0) == [2, 3, 6]
    assert fs.top_k(scores, 1) == [2]
    assert fs.top_k([0, 0, 0], 3) == []


def test_sharp_plate_scores_higher_than_blurry():
    rng = np.random.default_rng(0)
    sharp = rng.integers(0, 255, (120, 200, 3), dtype=np.uint8)
    blurry = np.full((120, 200, 3), 128, np.uint8)
    loc = lambda img: Box(10, 10, 150, 80, 0.9, "x")
    assert fs.frame_score(loc, sharp) > fs.frame_score(loc, blurry) == 0.0


def test_bigger_plate_scores_higher_and_none_is_zero():
    rng = np.random.default_rng(1)
    img = rng.integers(0, 255, (240, 320, 3), dtype=np.uint8)
    small = lambda i: Box(10, 10, 60, 30, 0.9, "x")
    big = lambda i: Box(10, 10, 200, 100, 0.9, "x")
    assert fs.frame_score(big, img) > fs.frame_score(small, img) > 0
    assert fs.frame_score(lambda i: None, img) == 0.0
