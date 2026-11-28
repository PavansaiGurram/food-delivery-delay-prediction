"""Shared performance metrics and delivery stage comparisons."""

from collections import defaultdict
from datetime import timezone
from statistics import median, quantiles
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from delivery.storage import from_db

GROUPS = ("none", "day", "hour", "zone", "restaurant", "distance_band")
STAGES = ("preparation_minutes", "pickup_wait_minutes", "travel_minutes")


def cohort(connection, start, end, group_by="none", timezone_name="UTC"):
    if start >= end or group_by not in GROUPS:
        raise ValueError("invalid_cohort")
    try:
        zone = timezone.utc if timezone_name == "UTC" else ZoneInfo(timezone_name)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("invalid_or_unavailable_timezone") from error
    rows = list(connection.execute(
        """SELECT * FROM delivery_outcomes WHERE placed_at >= ? AND placed_at < ?
           ORDER BY placed_at, order_id""", (start, end)
    ))
    groups = defaultdict(list)
    if group_by != "none":
        for row in rows:
            groups[group_key(row, group_by, zone)].append(row)
    return rows, dict(sorted(groups.items()))


def group_key(row, group_by, zone):
    if group_by in ("day", "hour"):
        local = from_db(row["placed_at"]).astimezone(zone)
        return local.date().isoformat() if group_by == "day" else f"{local.hour:02d}"
    if group_by in ("zone", "restaurant"):
        segment_id = row[f"{group_by}_id"]
        if segment_id is None:
            return "unknown"
        if segment_id == "unknown" or segment_id.startswith("id:"):
            return f"id:{segment_id}"
        return segment_id
    distance = row["estimated_distance_m"]
    if distance is None:
        return "unknown"
    if distance < 3000:
        return "<3 km"
    if distance < 6000:
        return "3–<6 km"
    return "6+ km"


def rate(count, total):
    return count / total if total else None


def summarize(rows):
    eligible = [row for row in rows if row["is_late"] is not None]
    late = [row for row in eligible if row["is_late"]]
    durations = [row["delivery_minutes"] for row in eligible]
    open_count = sum(row["status"] == "open" for row in rows)
    cancelled = sum(row["status"] == "cancelled" for row in rows)
    on_time = len(eligible) - len(late)
    return {
        "total": len(rows), "eligible": len(eligible), "open": open_count,
        "cancelled": cancelled, "excluded_delivered": len(rows) - len(eligible) - open_count - cancelled,
        "on_time": on_time, "late": len(late),
        "on_time_rate": rate(on_time, len(eligible)), "late_rate": rate(len(late), len(eligible)),
        "median_delivery_minutes": median(durations) if durations else None,
        "p90_delivery_minutes": (
            quantiles(durations, n=10, method="inclusive")[8] if len(durations) > 1
            else next(iter(durations), None)
        ),
        "median_minutes_late": median(row["minutes_late"] for row in late) if late else None,
        "low_volume": len(eligible) < 30,
    }


def compare_stages(rows):
    result = {}
    for name, label in (("on_time", 0), ("late", 1)):
        segment = [row for row in rows if row["is_late"] == label]
        stages = {}
        for stage in STAGES:
            values = [row[stage] for row in segment if row[stage] is not None]
            stages[stage] = {
                "valid_count": len(values), "eligible_count": len(segment),
                "coverage": rate(len(values), len(segment)),
                "median_minutes": median(values) if values else None,
            }
        result[name] = stages
    return result


def analyze(connection, start, end, group_by="none", timezone_name="UTC", *, drivers=False):
    rows, groups = cohort(connection, start, end, group_by, timezone_name)

    def metrics(records):
        result = summarize(records)
        if drivers:
            result["stages"] = compare_stages(records)
        return result

    return {"overall": metrics(rows), "groups": {key: metrics(group) for key, group in groups.items()}}
