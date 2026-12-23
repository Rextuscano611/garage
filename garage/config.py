from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent


def load() -> dict:
    with open(ROOT / "config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    for k in ("database", "snapshot_dir", "upload_dir"):
        cfg[k] = str(ROOT / cfg[k])
    return cfg
