"""Periodic capture: every ``--interval`` seconds take a screenshot, keep it
only if the app changed or the active window looks different enough from the
last saved capture.

Similarity is dHash over the active window region, taken from the 4x4 block
that changed most (see ``similarity.py``), so a new line in a small input box
counts even though the rest of the window is unchanged. On synthetic windows:
identical 1.0, thin caret blink 0.94-0.97, a word or a line typed into a chat
input box 0.84-0.92, one new terminal line 0.64, scroll 0.5, unrelated 0.4.

Every cycle logs one line (journal) and appends one record to
``~/.cache/linux_recall/daemon.jsonl`` for later dedup statistics.

OCR runs in the background (``ocr_queue.py``): in the cloud unless the
connection is metered, otherwise locally while the screen is locked.
"""

import argparse
import json
import logging
import signal
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from linux_recall.capture import Excluded, ocr_region_known, save, take
from linux_recall.ocr import CLOUD_POLICIES
from linux_recall.ocr_queue import OcrQueue, screen_locked
from linux_recall.paths import CACHE_DIR, DATA_DIR
from linux_recall.similarity import similarity

log = logging.getLogger("linux_recall")


def last_saved(data_dir: Path) -> tuple[str | None, str] | None:
    """(app, dhash) of the newest capture on disk, so a restart doesn't re-save the same screen."""
    for path in sorted((data_dir / "captures").glob("*/*.json"), reverse=True):
        record = json.loads(path.read_text())
        if digest := record["screenshot"].get("dhash"):  # schema >= 3
            window = record["window"] or {}
            return window.get("desktop_file") or window.get("app_name"), digest
    return None


def record_cycle(path: Path, started: datetime, **fields: Any) -> None:
    fields = {"time": started.isoformat(timespec="seconds"), **fields}
    with path.open("a") as f:
        f.write(json.dumps(fields, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture the screen periodically, skipping near-duplicates.")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--interval", type=float, default=60, help="seconds between screenshots")
    parser.add_argument("--threshold", type=float, default=0.95,
                        help="skip when same app and similarity >= this (0-1); similarity is that of the "
                             "most-changed block of a 4x4 grid, so a new line in a small box counts")
    parser.add_argument("--no-ocr", dest="ocr", action="store_false")
    parser.add_argument("--ocr-timeout", type=float, default=180,
                        help="seconds per cloud OCR attempt; OCR runs in the background, so this can be long")
    parser.add_argument("--cloud-ocr", choices=CLOUD_POLICIES, default="unmetered",
                        help="unmetered: no cloud OCR on a metered connection (e.g. a phone hotspot); "
                             "without the cloud, OCR waits for the screen to lock and runs locally")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    # stdout goes to the journal under systemd; no timestamps needed there
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(message)s")
    logging.getLogger("PIL").setLevel(logging.INFO)

    # finish the running cycle on SIGTERM (systemctl stop) instead of dying
    # between moving the image and writing its JSON; queued OCR resumes on the next start
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    for leftover in CACHE_DIR.glob("*.webp"):  # shots taken() but never saved or dropped
        leftover.unlink()
    last = last_saved(args.data_dir)
    stats_path = CACHE_DIR / "daemon.jsonl"
    counts = {"keep": 0, "skip": 0}
    queue = None
    if args.ocr:
        queue = OcrQueue(args.ocr_timeout, args.cloud_ocr)
        queue.start()
    log.info("started: interval=%ss threshold=%s last=%s, cycle log %s",
             args.interval, args.threshold, last and last[0], stats_path)

    while not stop.is_set():
        start = time.monotonic()
        started = datetime.now().astimezone()
        try:
            if screen_locked():
                counts["skip"] += 1
                log.info("SKIP  screen locked  [kept %(keep)d, skipped %(skip)d]", counts)
                record_cycle(stats_path, started, decision="skip", reason="locked")
            else:
                shot = take()
                # similarity is informative even across apps, but only same-app shots get deduplicated
                sim = similarity(last[1], shot.dhash) if last else None
                same_app = bool(last) and last[0] == shot.app
                if same_app and sim is not None and sim >= args.threshold:
                    decision, reason = "skip", "similar"
                    shot.image.unlink()
                else:
                    decision = "keep"
                    reason = ("first" if not last else "changed" if same_app
                              else f"app {last[0]} -> {shot.app}")
                counts[decision] += 1
                log.info("%-5s %-12s similarity %s (threshold %.2f)  %s  [kept %d, skipped %d]",
                         decision.upper(), shot.app, "  -  " if sim is None else f"{sim:.3f}",
                         args.threshold, reason, counts["keep"], counts["skip"])
                json_path = None
                if decision == "keep":
                    try:
                        json_path = save(shot, args.data_dir, "timer", ocr=False, ocr_timeout=args.ocr_timeout)
                        if queue and ocr_region_known(shot):
                            queue.add(shot.image, json_path, shot.region)
                    finally:
                        shot.image.unlink(missing_ok=True)
                    last = (shot.app, shot.dhash)
                record_cycle(stats_path, started, decision=decision, reason=reason, app=shot.app,
                             similarity=sim and round(sim, 4), threshold=args.threshold,
                             file=json_path and str(json_path))
        except Excluded as e:
            counts["skip"] += 1
            log.info("SKIP  excluded window (%s)  [kept %d, skipped %d]", e, counts["keep"], counts["skip"])
            record_cycle(stats_path, started, decision="skip", reason="excluded", app=str(e))
        except Exception:
            log.exception("capture cycle failed")
        if queue:
            queue.wake.set()  # re-check lock / network / breaker even when nothing new was queued
        stop.wait(max(1.0, args.interval - (time.monotonic() - start)))
    log.info("stopped")


if __name__ == "__main__":
    main()
