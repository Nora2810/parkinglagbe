"""Time helpers shared by all modules.

Convention for the whole project: booking times are stored as NAIVE server-local
wall-clock time (what the driver typed). Browsers may send ISO strings with a
timezone (e.g. ``...Z``); we convert those to server-local naive before saving,
and send them back with an explicit offset so every browser shows the same time.
"""
from datetime import datetime, timezone


def now_local() -> datetime:
    return datetime.now()


def to_local_naive(dt: datetime) -> datetime:
    """Aware -> server-local naive. Naive values are assumed to be local already."""
    if dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def local_iso(dt: datetime | None) -> str | None:
    """Naive server-local datetime -> ISO string with the local UTC offset."""
    if dt is None:
        return None
    return to_local_naive(dt).astimezone().isoformat()


def utc_to_local_naive(dt: datetime) -> datetime:
    """For columns stored as UTC (created_at, cancelled_at)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().replace(tzinfo=None)
