"""SQLite storage and idempotent order ingestion."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
RFC3339 = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?"
    r"(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)
PLACEMENT = ("placed_at", "original_promised_at", "restaurant_id", "zone_id", "estimated_distance_m")
MUTABLE = ("status", "ready_at", "picked_up_at", "delivered_at", "source_updated_at")


class Conflict(ValueError):
    """An identifier was reused with different content."""


def db_time(value):
    delta = value.astimezone(timezone.utc) - EPOCH
    return delta // timedelta(microseconds=1)


def parse_time(value):
    if not isinstance(value, str) or not RFC3339.fullmatch(value):
        raise ValueError("invalid_timestamp")
    try:
        return db_time(datetime.fromisoformat(value))
    except (ValueError, OverflowError) as error:
        raise ValueError("invalid_timestamp") from error


def from_db(value):
    return EPOCH + timedelta(microseconds=value)


def format_time(value):
    return from_db(value).isoformat().replace("+00:00", "Z")


def now():
    return db_time(datetime.now(timezone.utc))


def connect(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def migrate(connection):
    connection.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))


def valid_id(value):
    return isinstance(value, str) and bool(value.strip())


def normalize(row):
    if not isinstance(row, dict) or not valid_id(row.get("order_id")):
        raise ValueError("invalid_order_id")
    if row.get("status") not in ("open", "delivered", "cancelled"):
        raise ValueError("invalid_status")
    order = {field: row.get(field) for field in ("order_id", *PLACEMENT, *MUTABLE)}
    for field in ("placed_at", "original_promised_at", "source_updated_at"):
        order[field] = parse_time(order[field])
    for field in ("ready_at", "picked_up_at", "delivered_at"):
        if order[field] is not None:
            order[field] = parse_time(order[field])
    for field in ("restaurant_id", "zone_id"):
        if order[field] is not None and not valid_id(order[field]):
            raise ValueError("invalid_segment_id")
    distance = order["estimated_distance_m"]
    if distance is not None and (type(distance) is not int or not 0 <= distance < 2**63):
        raise ValueError("invalid_distance")
    return order


def store_order(connection, order, observed_at):
    current = connection.execute(
        "SELECT * FROM orders WHERE order_id = ?", (order["order_id"],)
    ).fetchone()
    if current is None:
        connection.execute(
            """INSERT INTO orders VALUES (:order_id, :placed_at, :original_promised_at,
                :restaurant_id, :zone_id, :estimated_distance_m, :status, :ready_at,
                :picked_up_at, :delivered_at, :source_updated_at)""",
            order,
        )
        action = "inserted"
    else:
        if any(order[field] != current[field] for field in PLACEMENT):
            raise ValueError("placement_snapshot_conflict")
        if order["source_updated_at"] < current["source_updated_at"]:
            return "unchanged"
        if order["source_updated_at"] == current["source_updated_at"]:
            if any(order[field] != current[field] for field in MUTABLE):
                raise ValueError("source_timestamp_conflict")
            return "unchanged"
        connection.execute(
            """UPDATE orders SET status = :status, ready_at = :ready_at,
               picked_up_at = :picked_up_at, delivered_at = :delivered_at,
               source_updated_at = :source_updated_at WHERE order_id = :order_id""",
            order,
        )
        action = "updated"
    connection.execute(
        """INSERT INTO order_revisions (order_id, observed_at, status, ready_at,
               picked_up_at, delivered_at, source_updated_at)
           VALUES (:order_id, :observed_at, :status, :ready_at, :picked_up_at,
               :delivered_at, :source_updated_at)""",
        {**order, "observed_at": observed_at},
    )
    return action


def ingest(connection, batch_id, rows, *, observed_at=None):
    if not valid_id(batch_id) or not isinstance(rows, list):
        raise ValueError("invalid_batch")
    payload = json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        received_at = now() if observed_at is None else observed_at
        previous = connection.execute(
            "SELECT * FROM ingestion_batches WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if previous:
            if digest != previous["payload_hash"]:
                raise Conflict("batch_id_conflict")
            return json.loads(previous["result_json"])
        counts = dict.fromkeys(("inserted", "updated", "unchanged", "rejected"), 0)
        rejections = []
        for index, row in enumerate(rows):
            try:
                counts[store_order(connection, normalize(row), received_at)] += 1
            except ValueError as error:
                order_id = row.get("order_id") if isinstance(row, dict) else None
                rejections.append({
                    "row_index": index,
                    "order_id": order_id if valid_id(order_id) else None,
                    "reason_code": str(error),
                })
                counts["rejected"] += 1
        if observed_at is None and (counts["inserted"] or counts["updated"]):
            connection.execute(
                """UPDATE dataset_metadata SET value = 'mixed'
                   WHERE key = 'data_source' AND value = 'synthetic'"""
            )
        result = {"batch_id": batch_id, **counts, "rejections": rejections}
        connection.execute(
            "INSERT INTO ingestion_batches VALUES (?, ?, ?, ?)",
            (batch_id, digest, received_at, json.dumps(result)),
        )
        connection.executemany(
            """INSERT INTO ingestion_rejections VALUES
               (:batch_id, :row_index, :order_id, :reason_code)""",
            ({"batch_id": batch_id, **error} for error in rejections),
        )
        return result
