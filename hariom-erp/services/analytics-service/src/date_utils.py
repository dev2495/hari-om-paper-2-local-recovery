from datetime import date, datetime
from fastapi import HTTPException

def parse_iso_date(value: str) -> date:
    return datetime.fromisoformat(value).date()

def parse_date_range(start_date: str, end_date: str) -> tuple[date, date]:
    start = parse_iso_date(start_date)
    end = parse_iso_date(end_date)
    if end < start:
        raise HTTPException(status_code=400, detail="end_date must be greater than or equal to start_date")
    return start, end


def plant_today() -> date:
    """Today in India (the plant's calendar), never the container's UTC date (30 Nov 2026, Stream E)."""
    import os
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo(os.getenv("PLANT_TIMEZONE", "Asia/Kolkata"))).date()
