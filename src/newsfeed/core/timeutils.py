from datetime import datetime


def parse_dt(s: str) -> datetime:
    # Expect "YYYY-MM-DD HH:MM:SS"
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def to_iso_seconds(dt: datetime) -> str:
    return dt.isoformat(sep=" ", timespec="seconds")
