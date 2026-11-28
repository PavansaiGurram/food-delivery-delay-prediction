from contextlib import closing
from unittest import TestCase
from unittest.mock import patch

from delivery.storage import connect, ingest, migrate
from delivery.synthetic import seed_orders
from test_storage_analytics import order


class SyntheticIsolationTest(TestCase):
    def test_demo_rejects_foreign_batches_even_when_order_ids_match_prefix(self):
        with closing(connect(":memory:")) as db, patch("delivery.synthetic.WEEKS", 1):
            migrate(db)
            seed_orders(db, 42)
            seed_orders(db, 42)
            self.assertEqual(db.execute("SELECT value FROM dataset_metadata").fetchone()[0], "synthetic")
            ingest(db, "manual", [order("demo-42-custom")])
            self.assertEqual(db.execute("SELECT value FROM dataset_metadata").fetchone()[0], "mixed")
            with self.assertRaisesRegex(ValueError, "separate output folder"):
                seed_orders(db, 42)
