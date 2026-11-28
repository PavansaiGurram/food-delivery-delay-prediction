"""Reproducible synthetic order stream with placement and outcome events."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from random import Random

from delivery.storage import db_time, ingest

START = datetime(2025, 1, 6, tzinfo=timezone.utc)
WEEKS = 8


def seed_orders(connection, seed=42):
    rng = Random(seed)
    events = defaultdict(list)
    for day in range(7 * WEEKS):
        for index in range(36):
            placed = START + timedelta(days=day, hours=rng.randrange(9, 23), minutes=rng.randrange(60))
            restaurant = rng.randrange(6)
            zone = rng.choice(["central", "east", "south", "west"])
            distance = rng.randrange(600, 9500)
            peak = int(placed.hour in (12, 13, 18, 19, 20))
            promised = placed + timedelta(minutes=round(29 + distance / 450))
            record = {
                "order_id": f"demo-{seed}-{day:02}-{index:02}",
                "placed_at": placed.isoformat(),
                "original_promised_at": promised.isoformat(),
                "restaurant_id": f"restaurant-{restaurant + 1}",
                "zone_id": zone, "estimated_distance_m": distance,
                "status": "open", "source_updated_at": placed.isoformat(),
            }
            events[db_time(placed)].append(record)
            disposition = rng.random()
            if disposition < 0.02:
                continue
            ready = placed + timedelta(minutes=max(4, rng.gauss(12 + 7 * peak + 7 * (restaurant == 4), 4)))
            picked_up = ready + timedelta(minutes=max(1, rng.gauss(4 + 4 * (zone == "east"), 2)))
            delivered = picked_up + timedelta(minutes=max(3, rng.gauss(5 + distance / 380 + 3 * peak, 4)))
            if disposition < 0.05:
                cancelled = placed + timedelta(minutes=3)
                events[db_time(cancelled)].append({
                    **record, "status": "cancelled", "source_updated_at": cancelled.isoformat(),
                })
                continue
            events[db_time(delivered + timedelta(minutes=rng.randrange(15)))].append({
                **record, "status": "delivered", "source_updated_at": delivered.isoformat(),
                "ready_at": ready.isoformat() if rng.random() > 0.08 else None,
                "picked_up_at": picked_up.isoformat() if rng.random() > 0.04 else None,
                "delivered_at": delivered.isoformat(),
            })
    batches = {f"demo-{seed}-{time}": (time, orders) for time, orders in sorted(events.items())}
    existing = connection.execute("SELECT batch_id FROM ingestion_batches")
    if any(row["batch_id"] not in batches for row in existing):
        raise ValueError("Use a separate output folder for the synthetic demonstration.")
    for batch_id, (time, orders) in batches.items():
        ingest(connection, batch_id, orders, observed_at=time)
    with connection:
        connection.execute(
            "INSERT OR IGNORE INTO dataset_metadata VALUES ('data_source', 'synthetic')"
        )
