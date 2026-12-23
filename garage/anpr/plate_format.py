"""Indian number plate format rules: validation, OCR-error correction, scoring."""
import re

STATE_CODES = {
    "AN", "AP", "AR", "AS", "BR", "CH", "CG", "DD", "DL", "DN", "GA", "GJ", "HP",
    "HR", "JH", "JK", "KA", "KL", "LA", "LD", "MH", "ML", "MN", "MP", "MZ", "NL",
    "OD", "OR", "PB", "PY", "RJ", "SK", "TG", "TN", "TR", "TS", "UK", "UP", "WB",
}

# Common OCR confusions, applied depending on whether a position must be a letter or a digit.
TO_DIGIT = {"O": "0", "D": "0", "Q": "0", "U": "0", "I": "1", "L": "1", "J": "1",
            "Z": "2", "S": "5", "B": "8", "G": "6", "T": "7", "A": "4"}
TO_LETTER = {"0": "O", "1": "I", "2": "Z", "5": "S", "8": "B", "6": "G", "4": "A", "7": "T"}

# Letters OCR commonly swaps in the state code. Used by _fix_state: an invalid prefix is
# repaired only if exactly ONE single-letter swap gives a valid state code (any state).
STATE_LOOKALIKES = {"M": "HNW", "H": "MNK", "N": "MH", "W": "MV", "V": "WU", "U": "VW",
                    "D": "OQ", "O": "DQ", "Q": "OD", "G": "C", "C": "GE", "E": "CF", "F": "E",
                    "P": "R", "R": "PB", "B": "RP", "K": "HX", "T": "I", "I": "T", "L": "I", "S": "5", "A": "4"}

# State(2 letters) + district(1-2 digits) + series(0-3 letters) + number(1-4 digits)
FULL_RE = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{1,4})$")


def clean(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _fix(ch: str, want: str) -> str:
    if want == "D":
        return TO_DIGIT.get(ch, ch)
    return TO_LETTER.get(ch, ch)


def normalize(text: str) -> str | None:
    """Coerce raw OCR text into a valid plate, e.g. 'MH15BJ5O1O' -> 'MH15BJ5010'.

    Tries every split of the string into state/district/series/number lengths and
    keeps the first one that becomes valid after letter/digit correction.
    """
    t = _fix_state(clean(text))
    n = len(t)
    if n < 6 or n > 11:
        return None
    best = None
    for dl in (2, 1):
        for sl in (2, 1, 3, 0):
            nl = n - 2 - dl - sl
            if not 1 <= nl <= 4:
                continue
            pattern = "LL" + "D" * dl + "L" * sl + "D" * nl
            fixed = "".join(_fix(c, w) for c, w in zip(t, pattern))
            m = FULL_RE.match(fixed)
            if m and m.group(1) in STATE_CODES and len(m.group(4)) == nl:
                # Prefer the standard 4-digit number, then fewest corrections.
                changes = sum(a != b for a, b in zip(t, fixed))
                key = (nl != 4, changes)
                if best is None or key < best[0]:
                    best = (key, fixed)
    return best[1] if best else None


def _fix_state(t: str) -> str:
    if len(t) < 2 or t[:2] in STATE_CODES:
        return t
    hits = set()
    for i in (0, 1):
        for alt in STATE_LOOKALIKES.get(t[i], ""):
            cand = t[:i] + alt + t[i + 1:2]
            if cand in STATE_CODES:
                hits.add(cand)
    if len(hits) == 1:
        return hits.pop() + t[2:]
    return t  # unknown or ambiguous: leave it, the plate gets flagged for review


def is_standard(plate: str) -> bool:
    """Full modern plate: state + 2-digit district + 1-3 series letters + 4 digits."""
    m = FULL_RE.match(plate)
    return bool(m) and len(m.group(2)) == 2 and len(m.group(3)) >= 1 and len(m.group(4)) == 4


def format_plate(plate: str) -> str:
    """'MH15BJ5010' -> 'MH 15 BJ 5010'."""
    m = FULL_RE.match(plate)
    if not m:
        return plate
    return " ".join(p for p in m.groups() if p)


def partial_score(text: str) -> float:
    """How plate-like a partial read is (e.g. 'FJ1850' from a rear bumper)."""
    t = clean(text)
    if re.fullmatch(r"[A-Z]{1,3}\d{4}", t):
        return 0.5
    if re.fullmatch(r"[A-Z]{2}\d{1,2}", t):
        return 0.3
    return 0.0
