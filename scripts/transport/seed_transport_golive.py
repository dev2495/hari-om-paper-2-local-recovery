#!/usr/bin/env python3
"""Load one plant's go-live transport masters: drivers, vehicles, opening tyre / battery fitment, fuel stations.

Offline: it writes straight to the production-service database (DATABASE_URL) with production-service's own rules
(src/services/transport.py), so numbers are normalised and checked exactly as the screens do. No API or login.

    DATABASE_URL=postgresql://…/productiondb \\
    python scripts/transport/seed_transport_golive.py --plant PLANT_A --file scripts/transport/golive_example.json [--apply]

- Preview (default): runs every row inside a transaction and rolls it back, then prints what would be created,
  what is already there, every row still marked "confirm": true, and every problem. Nothing is saved.
- --apply: the same run, committed in one transaction. It refuses while any row still says "confirm": true, unless
  --accept-unconfirmed is given (use only once the client has confirmed the values).
- Safe to run again: a vehicle whose number is already in the plant, a driver whose name is already there and a
  vehicle that already has tyre history are left as they are (reported as "kept").

Odometer readings may stay empty ("client to give reading at go-live"); fill them in the JSON or later on the vehicle.
Rows with "skip": true are ignored. A battery with no serial number is reported and left out.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "hariom-erp" / "services" / "production-service"


def _load_service():
    if not os.getenv("DATABASE_URL"):
        sys.exit("Set DATABASE_URL to the production-service database first.")
    sys.path.insert(0, str(SERVICE))
    os.environ.setdefault("MISSED_SLOT_WORKER_ENABLED", "0")
    from src.database import Base, SessionLocal, engine  # noqa: E402
    from src import models_transport  # noqa: E402
    from src.services import transport as svc  # noqa: E402
    from src.utils.auth import _normalize_plant_scope  # noqa: E402
    return Base, SessionLocal, engine, models_transport, svc, _normalize_plant_scope


def _confirm_rows(data: dict) -> list[str]:
    out = []
    for driver in data.get("drivers") or []:
        if driver.get("confirm") and not driver.get("skip"):
            out.append(f"driver {driver.get('name')}: {driver.get('note') or 'confirm'}")
    for vehicle in data.get("vehicles") or []:
        if vehicle.get("skip"):
            continue
        number = vehicle.get("vehicle_no")
        if vehicle.get("confirm"):
            out.append(f"vehicle {number}: " + " ".join(note for note in vehicle.get("notes") or [] if not note.startswith(("Odometer:", "History", "Last closing"))))
        for tyre in vehicle.get("tyres") or []:
            if tyre.get("confirm"):
                out.append(f"vehicle {number} tyre {tyre.get('position')} {tyre.get('serial_no')}: {tyre.get('note')}")
        battery = vehicle.get("battery") or {}
        if battery.get("confirm"):
            out.append(f"vehicle {number} battery: {battery.get('note')}")
    for station in data.get("fuel_stations") or []:
        if station.get("confirm") and not station.get("skip"):
            out.append(f"fuel station {station.get('name')}: {station.get('note')}")
    return out


def run(data: dict, plant_id: str, *, apply: bool) -> dict:
    Base, SessionLocal, engine, models, svc, _ = _load_service()
    Base.metadata.create_all(bind=engine, tables=models.TRANSPORT_TABLES)
    user = {"sub": "golive-seed", "roles": ["Owner"]}
    report = {"plant_id": plant_id, "created": [], "kept": [], "problems": [], "warnings": []}
    connection = engine.connect()
    outer = connection.begin()
    db = SessionLocal(bind=connection, join_transaction_mode="create_savepoint")
    try:
        drivers = {row.name.strip().lower(): row for row in db.query(models.TransportDriver).filter(models.TransportDriver.plant_id == plant_id).all()}
        for row in data.get("drivers") or []:
            if row.get("skip"):
                continue
            name = str(row.get("name") or "").strip()
            if not name:
                report["problems"].append("A driver row has no name.")
                continue
            if name.lower() in drivers:
                report["kept"].append(f"driver {name}")
                continue
            try:
                driver = models.TransportDriver(plant_id=plant_id)
                svc.apply_driver_fields(driver, {key: row.get(key) for key in ("name", "phone", "licence_no", "licence_valid_till", "employee_code",
                                                                               "default_incentive") if key in row}, creating=True)
                db.add(driver)
                db.commit()
                drivers[name.lower()] = driver
                report["created"].append(f"driver {name}")
            except Exception as exc:  # noqa: BLE001 - report every bad row, keep going
                db.rollback()
                report["problems"].append(f"driver {name}: {getattr(exc, 'detail', exc)}")
        for row in data.get("vehicles") or []:
            if row.get("skip"):
                continue
            number = row.get("vehicle_no")
            try:
                display, key = svc.normalise_vehicle_no(number)
            except Exception as exc:  # noqa: BLE001
                report["problems"].append(f"vehicle {number!r}: {getattr(exc, 'detail', exc)}")
                continue
            existing = db.query(models.TransportVehicle).filter(models.TransportVehicle.plant_id == plant_id, models.TransportVehicle.vehicle_key == key).first()
            body = {field: row.get(field) for field in ("vehicle_no", "vehicle_type", "make", "model", "body_size", "capacity_kg", "fuel_type",
                                                        "opening_odometer_km", "opening_odometer_date", "service_interval_km",
                                                        "service_interval_months", "tyre_positions", "documents", "active") if row.get(field) is not None}
            body["vehicle_no"] = display
            body["notes"] = "\n".join(note for note in row.get("notes") or [] if not note.startswith("History")) or None
            if row.get("default_driver"):
                driver = drivers.get(str(row["default_driver"]).strip().lower())
                if driver is None:
                    report["warnings"].append(f"vehicle {display}: default driver {row['default_driver']} is not in the drivers list; left empty.")
                else:
                    body["default_driver_id"] = str(driver.id)
            if row.get("opening_odometer_km") is None:
                report["warnings"].append(f"vehicle {display}: no odometer reading yet (client to give it at go-live).")
            try:
                if existing:
                    report["kept"].append(f"vehicle {display}")
                    vehicle_id = existing.id
                else:
                    vehicle_id = svc.create_vehicle(db, plant_id, body, user)["id"]
                    report["created"].append(f"vehicle {display}")
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                report["problems"].append(f"vehicle {display}: {getattr(exc, 'detail', exc)}")
                continue
            fitments = [{key: tyre.get(key) for key in ("position", "serial_no", "make", "fitted_on", "rate", "fitted_km")}
                        for tyre in row.get("tyres") or [] if not tyre.get("skip")]
            battery = row.get("battery") or {}
            if battery and not battery.get("skip"):
                if battery.get("serial_no"):
                    fitments.append({"position": "BATTERY", **{key: battery.get(key) for key in ("serial_no", "make", "fitted_on", "rate")}})
                else:
                    report["warnings"].append(f"vehicle {display}: battery left out, no serial number yet.")
            if not fitments:
                continue
            has_history = db.query(models.TransportTyreFitment.id).filter(models.TransportTyreFitment.vehicle_id == vehicle_id,
                                                                          models.TransportTyreFitment.status == "ACTIVE").first()
            if has_history:
                report["kept"].append(f"tyres of {display} (already has tyre history)")
                continue
            try:
                svc.load_opening_tyres(db, [plant_id], vehicle_id, fitments)
                report["created"].append(f"{len(fitments)} opening tyre/battery row(s) on {display}")
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                report["problems"].append(f"tyres of {display}: {getattr(exc, 'detail', exc)}")
        stations = {row.name.strip().lower() for row in db.query(models.TransportFuelStation).filter(models.TransportFuelStation.plant_id == plant_id).all()}
        for row in data.get("fuel_stations") or []:
            if row.get("skip"):
                continue
            name = str(row.get("name") or "").strip()
            if name.lower() in stations:
                report["kept"].append(f"fuel station {name}")
                continue
            try:
                station = models.TransportFuelStation(plant_id=plant_id)
                svc.apply_station_fields(station, {key: row.get(key) for key in ("name", "has_account", "opening_balance") if row.get(key) is not None},
                                         creating=True)
                db.add(station)
                db.commit()
                report["created"].append(f"fuel station {name}")
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                report["problems"].append(f"fuel station {name}: {getattr(exc, 'detail', exc)}")
        if apply and not report["problems"]:
            outer.commit()
            report["saved"] = True
        else:
            outer.rollback()
            report["saved"] = False
    finally:
        db.close()
        connection.close()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plant", required=True, help="Plant UUID or code alias (PLANT_A, PLANT_B).")
    parser.add_argument("--file", default=str(Path(__file__).with_name("golive_example.json")))
    parser.add_argument("--apply", action="store_true", help="Save. Without it nothing is saved.")
    parser.add_argument("--accept-unconfirmed", action="store_true", help="Apply even though some rows still say confirm: true.")
    parser.add_argument("--report", help="Also write the report as JSON to this path.")
    args = parser.parse_args(argv)
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    pending = _confirm_rows(data)
    if args.apply and pending and not args.accept_unconfirmed:
        print(f"{len(pending)} row(s) still need the client's confirmation; nothing was saved:")
        for line in pending:
            print("  -", line)
        return 2
    *_, normalise = _load_service()
    plant_id = normalise(args.plant)
    report = run(data, plant_id, apply=args.apply)
    report["to_confirm"] = pending
    print(("SAVED" if report["saved"] else "PREVIEW (nothing saved)") + f" for plant {plant_id}")
    for section in ("created", "kept", "warnings", "problems", "to_confirm"):
        if report[section]:
            print(f"{section.replace('_', ' ').capitalize()} ({len(report[section])}):")
            for line in report[section]:
                print("  -", line)
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
