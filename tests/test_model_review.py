from contextlib import closing
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from delivery.model import probability, train
from delivery.report import render
from delivery.storage import connect, db_time, ingest, migrate


class SingleClassCohortTest(TestCase):
    def test_single_class_validation_and_test_are_reported(self):
        start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        cutoffs = [db_time(start + timedelta(days=day)) for day in range(4)]
        for test_late in (False, True):
            with self.subTest(test_late=test_late), closing(connect(":memory:")) as db:
                migrate(db)
                for index, (day, late) in enumerate(((0, False), (0, True), (1, False), (2, test_late))):
                    placed = start + timedelta(days=day, hours=12)
                    promised = placed + timedelta(minutes=30)
                    delivered = promised + timedelta(minutes=5 if late else -5)
                    ingest(db, f"batch-{index}", [{
                        "order_id": f"order-{index}",
                        "placed_at": placed.isoformat(),
                        "original_promised_at": promised.isoformat(),
                        "delivered_at": delivered.isoformat(),
                        "source_updated_at": delivered.isoformat(),
                        "status": "delivered",
                    }], observed_at=db_time(delivered))

                placed = start + timedelta(days=2, hours=12)
                observed = placed + timedelta(hours=1)
                valid_promise = placed + timedelta(minutes=30)
                for name, status, promise, delivery in (
                    ("open", "open", valid_promise, None),
                    ("cancelled", "cancelled", valid_promise, None),
                    ("missing-delivery", "delivered", valid_promise, None),
                    ("future-delivery", "delivered", valid_promise, start + timedelta(days=4)),
                    ("invalid-promise", "delivered", placed - timedelta(minutes=1), observed),
                    ("seen-after-cutoff", "open", valid_promise, None),
                ):
                    ingest(db, name, [{
                        "order_id": name,
                        "placed_at": placed.isoformat(),
                        "original_promised_at": promise.isoformat(),
                        "delivered_at": delivery.isoformat() if delivery is not None else None,
                        "source_updated_at": observed.isoformat(),
                        "status": status,
                    }], observed_at=(
                        cutoffs[-1] + 1 if name == "seen-after-cutoff" else db_time(observed)
                    ))

                artifact = train(db, *cutoffs, cutoffs[-1], "synthetic-fixture")
                self.assertEqual(artifact["coverage"]["test"], {
                    "cohort_orders": 7, "eligible_orders": 1, "cancelled_orders": 1,
                    "excluded_delivered_orders": 1, "unresolved_orders": 4,
                    "unresolved_share": 4 / 7,
                })
                self.assertEqual(artifact["alert_threshold"], 1.0)
                self.assertEqual(artifact["test_metrics"]["alerts"], 0)
                self.assertEqual(artifact["test_metrics"]["average_precision"], 1.0 if test_late else None)
                if not test_late:
                    report = render(db, cutoffs[0], cutoffs[-1], artifact)
                    self.assertIn("Average precision is undefined", report)

    def test_threshold_one_always_suppresses_even_saturated_scores(self):
        self.assertLess(probability(100), 1.0)
