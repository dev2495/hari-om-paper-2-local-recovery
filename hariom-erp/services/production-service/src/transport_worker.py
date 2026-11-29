"""Transport reminders on a timer (R3, 29 Nov 2026), the same in-process pattern as ``missed_slot_worker``.

Every 30 minutes (TRANSPORT_SWEEP_SECONDS) each plant with transport data gets, once per day per item
(``transport_notice_log``), a notification to Transport and PlantManager when:

- a trip has been open for more than 24 h without its closing km;
- a vehicle document (insurance, PUC, fitness, permit, road tax, RC) or a driver's licence is 15 days or less
  from expiry, or already expired;
- a service is due (km at or past last service km + interval, or date at or past last service + months).

Lists and the vehicle page compute these flags on read, so nothing on screen depends on this thread.
"""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime
from typing import Optional

from .database import SessionLocal

log = logging.getLogger(__name__)
INTERVAL_SECONDS = int(os.getenv("TRANSPORT_SWEEP_SECONDS", "1800"))
_stop = threading.Event()


def sweep_once(now: Optional[datetime] = None) -> int:
    from .services import transport as svc

    db = SessionLocal()
    sent = 0
    try:
        for plant_id in svc.transport_plants(db):
            try:
                sent += svc.send_reminders(db, plant_id, now)
                db.commit()
            except Exception:
                db.rollback()
                log.exception("transport reminder sweep failed for plant %s", plant_id)
    finally:
        db.close()
    return sent


def run() -> None:
    while not _stop.wait(INTERVAL_SECONDS):
        if os.getenv("ERP_MAINTENANCE", "0") == "1":
            continue
        try:
            count = sweep_once()
            if count:
                log.info("transport sweep sent %s reminder(s)", count)
        except Exception:
            log.exception("transport reminder sweep failed")


def start() -> None:
    if os.getenv("TRANSPORT_WORKER_ENABLED", "1") == "1":
        _stop.clear()
        threading.Thread(target=run, daemon=True, name="transport-sweep").start()


def stop() -> None:
    _stop.set()
