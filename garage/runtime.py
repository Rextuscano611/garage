"""Shared process-wide state: config, timezone, logging, DB access, the plate engine."""
import logging
import threading
import time
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

from . import config as config_mod
from .storage import connect

cfg = config_mod.load()
TZ = ZoneInfo(cfg["timezone"])
LOG_DIR = config_mod.ROOT / "logs"
LOG_FILE = LOG_DIR / "garage.log"


def setup_logging() -> logging.Logger:
    LOG_DIR.mkdir(exist_ok=True)
    logger = logging.getLogger("garage")
    if logger.handlers:
        return logger
    logger.setLevel(getattr(logging, str(cfg.get("log_level", "INFO")).upper(), logging.INFO))
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    logger.propagate = False
    return logger


setup_logging()
log = logging.getLogger("garage.runtime")


def db():
    return connect(cfg["database"])


_reader = None
_init_lock = threading.Lock()
READ_LOCK = threading.Lock()   # the engine is not verified thread-safe: one read at a time


def get_reader():
    global _reader
    with _init_lock:
        if _reader is None:
            from .anpr import PlateReader
            a = cfg["anpr"]
            log.info("loading plate models (roi=%s, paddle=%s)...", a["roi"], a["use_paddle"])
            t = time.time()
            _reader = PlateReader(roi=a["roi"], use_paddle=a["use_paddle"])
            log.info("plate models loaded in %.1fs", time.time() - t)
    return _reader


def read_plate(img):
    rd = get_reader()
    with READ_LOCK:
        return rd.read(img)


def locate_plate(img):
    """Cheap plate localisation (detector only). Returns a Box or None."""
    rd = get_reader()
    with READ_LOCK:
        return rd.locate(img)


def locate_plates(img):
    """All plate boxes in a frame (detector only). Returns a list of Box."""
    rd = get_reader()
    with READ_LOCK:
        return rd.locate_all(img)
