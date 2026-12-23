"""Combine OCR readings from several frames/photos of one vehicle."""
from collections import defaultdict
from dataclasses import dataclass

from .plate_rules import clean_plate


@dataclass
class VoteResult:
    plate: str | None
    confidence: float
    needs_review: bool


def vote(readings: list[tuple[str, float]], min_confidence: float = 0.60) -> VoteResult:
    """readings: [(ocr_text, ocr_confidence), ...]"""
    scores: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    best_invalid: tuple[str, float] | None = None

    for text, conf in readings:
        r = clean_plate(text)
        if r.valid and r.plate:
            scores[r.plate] += conf
            counts[r.plate] += 1
        elif r.plate and (best_invalid is None or conf > best_invalid[1]):
            best_invalid = (r.plate, conf)

    if scores:
        plate = max(scores, key=scores.get)
        avg = scores[plate] / counts[plate]
        return VoteResult(plate, round(avg, 3), avg < min_confidence)
    if best_invalid:
        return VoteResult(best_invalid[0], best_invalid[1], True)
    return VoteResult(None, 0.0, True)
