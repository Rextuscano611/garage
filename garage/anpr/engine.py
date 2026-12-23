"""Offline number-plate reader (from Grainotch), adapted for Garage.

Pipeline:
  1. Find plate candidates: YOLO plate detector (full frame + zoomed ROI)
     and yellow-region search (Indian commercial plates are yellow).
  2. OCR each candidate as one line and as two lines (top/bottom halves), with
     fast-plate-ocr on every candidate and PaddleOCR (optional) on the most promising ones.
  3. Combine line reads from both engines, correct OCR mistakes using Indian plate
     format rules, and pick the best read.
"""
import logging
import os
from dataclasses import dataclass, field

import cv2
import numpy as np

from .plate_format import clean, format_plate, is_standard, normalize, partial_score

logging.getLogger("open_image_models").setLevel(logging.WARNING)
logging.getLogger("fast_plate_ocr").setLevel(logging.WARNING)

# Area of the frame searched (x1, y1, x2, y2 as fractions). Full frame by default;
# narrow it in config.yaml once the gate camera is fixed.
DEFAULT_ROI = (0.0, 0.0, 1.0, 1.0)

OK_THRESHOLD = 0.75     # at or above: accept
CHECK_THRESHOLD = 0.35  # between: accept but flag for review


@dataclass
class Box:
    x1: int
    y1: int
    x2: int
    y2: int
    score: float
    source: str


@dataclass
class PlateResult:
    status: str                      # "ok" | "check" | "not_found"
    plate: str = ""                  # e.g. "MH15BJ5010"
    display: str = ""                # e.g. "MH 15 BJ 5010"
    confidence: float = 0.0
    box: tuple | None = None
    crop: np.ndarray | None = field(default=None, repr=False)
    candidates: list = field(default_factory=list, repr=False)


class PlateReader:
    def __init__(self, roi=DEFAULT_ROI, use_paddle=True):
        from fast_plate_ocr import LicensePlateRecognizer
        from open_image_models import LicensePlateDetector

        self.roi = tuple(roi)
        self.detector = LicensePlateDetector(
            detection_model="yolo-v9-s-608-license-plate-end2end", conf_thresh=0.15
        )
        self.ocr = LicensePlateRecognizer("cct-s-v2-global-model")
        self.paddle = None
        if use_paddle:
            os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
            from paddleocr import TextRecognition
            self.paddle = TextRecognition(model_name="PP-OCRv5_server_rec")

    # ---------- candidate search ----------

    def _detect(self, img, offset=(0, 0), scale=1.0, source="yolo"):
        boxes = []
        for d in self.detector.predict(img):
            b = d.bounding_box
            boxes.append(Box(
                int(b.x1 / scale) + offset[0], int(b.y1 / scale) + offset[1],
                int(b.x2 / scale) + offset[0], int(b.y2 / scale) + offset[1],
                float(d.confidence), source,
            ))
        return boxes

    def _yellow_regions(self, img, rx1, ry1, rx2, ry2):
        hsv = cv2.cvtColor(img[ry1:ry2, rx1:rx2], cv2.COLOR_BGR2HSV)
        # Sun-faded plates drop to ~70 saturation, so keep the lower bound loose.
        mask = cv2.inRange(hsv, (10, 55, 90), (38, 255, 255))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 9), np.uint8))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            if w < 35 or h < 14 or w * h > 25000:
                continue
            if not 0.9 <= w / h <= 5.5:
                continue
            fill = cv2.contourArea(c) / (w * h)
            if fill < 0.45:
                continue
            boxes.append(Box(x + rx1, y + ry1, x + w + rx1, y + h + ry1, 0.3 * fill, "yellow"))
        return sorted(boxes, key=lambda b: -(b.x2 - b.x1) * (b.y2 - b.y1))[:16]

    def _candidates(self, img):
        H, W = img.shape[:2]
        rx1, ry1, rx2, ry2 = (int(self.roi[0] * W), int(self.roi[1] * H),
                              int(self.roi[2] * W), int(self.roi[3] * H))
        zoom = cv2.resize(img[ry1:ry2, rx1:rx2], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        boxes = self._detect(zoom, (rx1, ry1), 2.0, "yolo-roi")
        boxes += self._detect(img, source="yolo-full")
        boxes += self._yellow_regions(img, rx1, ry1, rx2, ry2)
        return _dedupe(boxes)

    # ---------- OCR ----------

    def _ocr(self, crops):
        rgb = [cv2.cvtColor(c, cv2.COLOR_BGR2RGB) for c in crops]
        preds = self.ocr.run(rgb, return_confidence=True)
        out = []
        for p in preds:
            probs = p.char_probs if p.char_probs is not None else [0.0]
            text = clean(p.plate)
            out.append((text, float(np.mean(probs[: max(len(text), 1)]))))
        return out

    def _paddle_ocr(self, crops):
        outs = self.paddle.predict(crops)
        return [(clean(o["rec_text"]), float(o["rec_score"])) for o in outs]

    def _crops(self, img, b: Box):
        """Plate crop (3x upscaled) plus its top and bottom halves for 2-line plates."""
        H, W = img.shape[:2]
        px, py = int((b.x2 - b.x1) * 0.08) + 2, int((b.y2 - b.y1) * 0.12) + 2
        crop = img[max(b.y1 - py, 0):min(b.y2 + py, H), max(b.x1 - px, 0):min(b.x2 + px, W)]
        crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        h = crop.shape[0]
        return crop, [crop, crop[: int(h * 0.56)], crop[int(h * 0.44):]]

    def _combine(self, b: Box, reads):
        """reads: {engine: [(full), (top), (bot)]} each (text, conf). Returns scored plates."""
        options = []  # (text, conf, mode)
        for eng, (full, top, bot) in reads.items():
            options.append((full[0], full[1], f"1-line/{eng}"))
        # Top line from one engine + bottom line from any engine.
        for e1, r1 in reads.items():
            for e2, r2 in reads.items():
                top, bot = r1[1], r2[2]
                options.append((top[0] + bot[0], (top[1] + bot[1]) / 2, f"2-line/{e1}+{e2}"))

        results = []
        for text, conf, mode in options:
            plate = normalize(text)
            if plate:
                corrections = sum(a != c for a, c in zip(text, plate))
                score = 0.55 + 0.35 * conf + 0.10 * min(b.score / 0.6, 1.0) - 0.08 * corrections
                if not is_standard(plate):
                    # Valid-looking but unusual (no series letters / short number): never auto-accept.
                    score = min(score, OK_THRESHOLD - 0.15)
                results.append((score, plate, text, mode))
        # Partial reads (e.g. only 'FJ1850' visible) are kept as low-confidence hints.
        for eng, lines in reads.items():
            for text, conf in lines:
                ps = partial_score(text)
                if ps:
                    results.append((ps * conf, text, text, f"partial/{eng}"))
        return results

    # ---------- public API ----------

    def locate(self, img: np.ndarray) -> Box | None:
        """Cheap pass used to choose good video frames: best plate box from the detector only."""
        boxes = self._detect(img, source="yolo-full")
        return max(boxes, key=lambda b: b.score) if boxes else None

    def locate_all(self, img: np.ndarray) -> list[Box]:
        """Every plate box the detector sees (several vehicles in one frame)."""
        return _dedupe(self._detect(img, source="yolo-full"))

    def read(self, img: np.ndarray, paddle_top_k: int = 4) -> PlateResult:
        boxes = self._candidates(img)
        prepared = [self._crops(img, b) for b in boxes]
        fast = self._ocr([c for _, parts in prepared for c in parts]) if boxes else []
        reads = [{"fast": fast[i * 3:i * 3 + 3]} for i in range(len(boxes))]

        if self.paddle is not None and boxes:
            # PaddleOCR is slower, so only run it on the most promising candidates.
            def promise(i):
                best = max((r[0] for r in self._combine(boxes[i], reads[i])), default=0.0)
                return best + 0.3 * boxes[i].score
            top_idx = sorted(range(len(boxes)), key=promise, reverse=True)[:paddle_top_k]
            paddle = self._paddle_ocr([c for i in top_idx for c in prepared[i][1]])
            for n, i in enumerate(top_idx):
                reads[i]["paddle"] = paddle[n * 3:n * 3 + 3]

        best = None
        all_reads = []
        for b, (crop, _), r in zip(boxes, prepared, reads):
            for score, plate, raw, mode in self._combine(b, r):
                all_reads.append(dict(plate=plate, raw=raw, mode=mode, score=round(score, 3),
                                      source=b.source, box=(b.x1, b.y1, b.x2, b.y2)))
                if best is None or score > best[0]:
                    best = (score, plate, b, crop)

        # The same plate from several reads/engines is more trustworthy; disagreement less so.
        if best and normalize(best[1]):
            full_reads = [r for r in all_reads if not r["mode"].startswith("partial")]
            agree = sum(1 for r in full_reads if r["plate"] == best[1])
            rivals = {r["plate"] for r in full_reads if r["score"] > best[0] - 0.1} - {best[1]}
            bonus = min(0.03 * (agree - 1), 0.1) - 0.1 * len(rivals)
            best = (min(best[0] + bonus, 0.99),) + best[1:]

        all_reads.sort(key=lambda r: -r["score"])
        if best is None or best[0] < CHECK_THRESHOLD:
            return PlateResult(status="not_found", candidates=all_reads)

        score, plate, b, crop = best
        status = "ok" if score >= OK_THRESHOLD else "check"
        display = format_plate(plate) if normalize(plate) else plate
        return PlateResult(status=status, plate=plate, display=display,
                           confidence=round(score, 2), box=(b.x1, b.y1, b.x2, b.y2),
                           crop=crop, candidates=all_reads)


def _dedupe(boxes, iou_thresh=0.5):
    boxes = sorted(boxes, key=lambda b: -b.score)
    kept = []
    for b in boxes:
        if all(_iou(b, k) < iou_thresh for k in kept):
            kept.append(b)
    return kept


def _iou(a: Box, b: Box):
    ix = max(0, min(a.x2, b.x2) - max(a.x1, b.x1))
    iy = max(0, min(a.y2, b.y2) - max(a.y1, b.y1))
    inter = ix * iy
    union = (a.x2 - a.x1) * (a.y2 - a.y1) + (b.x2 - b.x1) * (b.y2 - b.y1) - inter
    return inter / union if union else 0.0
