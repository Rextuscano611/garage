"""Score the plate reader on labelled images.

1. Put images in test_images/
2. List them in ground_truth.csv (header: image,plate). Leave plate empty for images with no plate.
3. python evaluate.py [-v]
"""
import csv
import sys
import time
from pathlib import Path

import cv2

from garage import config
from garage.anpr import PlateReader

ROOT = Path(__file__).parent
verbose = "-v" in sys.argv
cfg = config.load()
reader = PlateReader(roi=cfg["anpr"]["roi"], use_paddle=cfg["anpr"]["use_paddle"])
rows = list(csv.DictReader(open(ROOT / "ground_truth.csv")))
exact = with_plate = no_plate_ok = no_plate = 0

print(f"{'image':<24} {'expected':<12} {'got':<14} {'status':<10} {'conf':>5}  result")
for row in rows:
    img = cv2.imread(str(ROOT / "test_images" / row["image"]))
    if img is None:
        print(f"{row['image']:<24} (cannot read file)")
        continue
    t = time.time()
    r = reader.read(img)
    ms = (time.time() - t) * 1000
    want = row["plate"]
    if want:
        with_plate += 1
        hit = r.plate == want
        exact += hit
        verdict = "CORRECT" if hit else ("partial" if r.plate and r.plate in want else "WRONG")
    else:
        no_plate += 1
        hit = r.status == "not_found"
        no_plate_ok += hit
        verdict = "CORRECT (no plate)" if hit else "FALSE READ"
    print(f"{row['image']:<24} {want or '-':<12} {r.plate or '-':<14} {r.status:<10} "
          f"{r.confidence:>5.2f}  {verdict}  ({ms:.0f} ms)")
    if verbose:
        for c in r.candidates[:5]:
            print(f"      {c}")

print(f"\nPlates read exactly: {exact}/{with_plate}")
print(f"No-plate images correctly left empty: {no_plate_ok}/{no_plate}")
