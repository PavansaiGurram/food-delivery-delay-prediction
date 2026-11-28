from contextlib import closing
from unittest import TestCase

from delivery.analytics import analyze
from delivery.storage import Conflict, connect, ingest, migrate, parse_time


def order(order_id, **overrides):
    return {
        "order_id": order_id, "status": "delivered",
        "placed_at": "2025-01-01T12:00:00Z",
        "original_promised_at": "2025-01-01T12:30:00Z",
        "picked_up_at": "2025-01-01T12:20:00Z",
        "delivered_at": "2025-01-01T12:30:00Z",
        "source_updated_at": "2025-01-01T13:00:00Z",
        **overrides,
    }


class StorageAnalyticsTest(TestCase):
    def test_replay_and_revisions(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            rows = [order("a", status="open", delivered_at=None), {}]
            first = ingest(db, "first", rows, observed_at=1)
            self.assertEqual((first["inserted"], first["rejected"]), (1, 1))
            self.assertEqual(ingest(db, "first", rows), first)
            with self.assertRaises(Conflict):
                ingest(db, "first", [])
            result = ingest(db, "second", [
                order("a"),
                order("a", source_updated_at="2025-01-01T14:00:00Z"),
                order("a", source_updated_at="2025-01-01T12:00:00Z"),
                order("a", original_promised_at="2025-01-01T12:31:00Z"),
            ], observed_at=2)
            self.assertEqual((result["updated"], result["unchanged"], result["rejected"]), (1, 1, 2))
            revisions = db.execute("SELECT status FROM order_revisions ORDER BY revision_id")
            self.assertEqual([row[0] for row in revisions], ["open", "delivered"])

    def test_boundaries_and_stage_coverage(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            ingest(db, "orders", [
                order("early", delivered_at="2025-01-01T12:29:59Z"),
                order("equal"),
                order("late", delivered_at="2025-01-01T12:30:00.000001Z"),
                order("excluded", delivered_at=None),
                order("open", status="open", delivered_at=None),
                order("cancelled", status="cancelled", delivered_at=None),
            ])
            result = analyze(db, parse_time("2025-01-01T12:00:00Z"),
                             parse_time("2025-01-01T13:00:00Z"), "zone", drivers=True)
            metrics = result["overall"]
            self.assertEqual((metrics["total"], metrics["eligible"], metrics["late"]), (6, 3, 1))
            self.assertEqual(metrics["excluded_delivered"], 1)
            self.assertEqual(metrics["stages"]["late"]["travel_minutes"]["coverage"], 1)
            self.assertEqual(metrics["stages"]["late"]["preparation_minutes"]["coverage"], 0)
            self.assertEqual(result["groups"]["unknown"]["on_time"], 2)

    def test_invalid_offset_is_rejected_without_dropping_valid_rows(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            result = ingest(db, "orders", [
                order("invalid", placed_at="2025-01-01T12:00:00+00:60"),
                order("valid", placed_at="2025-01-01T17:30:00+05:30"),
            ])
            self.assertEqual((result["inserted"], result["rejected"]), (1, 1))
            self.assertEqual(result["rejections"][0]["reason_code"], "invalid_timestamp")
            stored = db.execute("SELECT placed_at FROM orders").fetchone()
            self.assertEqual(stored["placed_at"], parse_time("2025-01-01T12:00:00Z"))

    def test_missing_segment_does_not_merge_with_literal_identifiers(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            for index, segment_id in enumerate((None, "unknown", "id:unknown")):
                ingest(db, f"batch-{index}", [order(
                    f"order-{index}", zone_id=segment_id, restaurant_id=segment_id
                )])
            start = parse_time("2025-01-01T12:00:00Z")
            end = parse_time("2025-01-01T13:00:00Z")
            for dimension in ("zone", "restaurant"):
                with self.subTest(dimension=dimension):
                    groups = analyze(db, start, end, dimension)["groups"]
                    self.assertEqual(
                        {name: item["total"] for name, item in groups.items()},
                        {"unknown": 1, "id:unknown": 1, "id:id:unknown": 1},
                    )

    def test_synthetic_provenance_changes_only_for_accepted_live_writes(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            with db:
                db.execute(
                    "INSERT INTO dataset_metadata (key, value) VALUES ('data_source', 'synthetic')"
                )
            seed = [order("seed")]
            ingest(db, "seed", seed, observed_at=1)
            ingest(db, "seed", seed)
            ingest(db, "invalid", [{}])
            ingest(db, "unchanged", seed)
            source = "SELECT value FROM dataset_metadata WHERE key = 'data_source'"
            self.assertEqual(db.execute(source).fetchone()[0], "synthetic")
            ingest(db, "live", [order("live")])
            self.assertEqual(db.execute(source).fetchone()[0], "mixed")
