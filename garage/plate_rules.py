"""Plate validation used by voting, visits and manual corrections.

Core OCR-error correction lives in garage.anpr.plate_format (from Grainotch);
this adds BH-series support and a simple valid/invalid verdict.
"""
import re
from dataclasses import dataclass

from .anpr.plate_format import FULL_RE, clean, normalize

BH_RE = re.compile(r"^(\d{2})BH(\d{4})([A-Z]{2})$")
_TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "G": "6", "T": "7", "B": "8"}
_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "5": "S", "6": "G", "7": "T", "8": "B", "4": "A"}


@dataclass
class PlateResult:
    plate: str | None      # normalised plate or None if unusable
    valid: bool            # matches an Indian format (state code checked, 4-digit number)
    fmt: str               # "standard" | "bh" | "invalid"
    raw: str


def _bh(raw: str) -> str | None:
    if len(raw) != 10 or raw[2:4] not in ("BH", "8H", "BN"):
        return None
    d = lambda s: "".join(_TO_DIGIT.get(c, c) for c in s)
    l = lambda s: "".join(_TO_LETTER.get(c, c) for c in s)
    fixed = d(raw[:2]) + "BH" + d(raw[4:8]) + l(raw[8:])
    return fixed if BH_RE.match(fixed) else None


def clean_plate(text: str) -> PlateResult:
    raw = clean(text or "")
    bh = _bh(raw)
    if bh:
        return PlateResult(bh, True, "bh", raw)
    norm = normalize(raw)
    if norm:
        m = FULL_RE.match(norm)
        return PlateResult(norm, len(m.group(4)) == 4, "standard", raw)
    return PlateResult(raw if len(raw) >= 6 else None, False, "invalid", raw)
