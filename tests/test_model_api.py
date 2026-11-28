from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from delivery.api import ApiError, dispatch, handler
from delivery.model import evaluate, labeled, select_threshold, snapshot
from delivery.storage import connect, ingest, migrate, parse_time
from test_storage_analytics import order


class ModelTest(TestCase):
    def test_correction_is_invisible_until_observed(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            early = parse_time("2025-01-01T14:00:00Z")
            late = parse_time("2025-01-01T16:00:00Z")
            ingest(db, "first", [order("a")], observed_at=early)
            ingest(db, "correction", [
                order("a", delivered_at="2025-01-01T12:40:00Z",
                      source_updated_at="2025-01-01T15:00:00Z")
            ], observed_at=late)
            for cutoff, expected in ((early - 1, []), (early, [0]), (late, [1])):
                self.assertEqual(
                    [label for _, label in labeled(snapshot(db, 0, early, cutoff), cutoff)],
                    expected,
                )

    def test_threshold_and_average_precision_keep_ties_together(self):
        scores = [(0.8, 1), (0.8, 0), (0.4, 1), (0.2, 0)]
        self.assertEqual(select_threshold(scores), 0.4)
        result = evaluate(scores, 0.8)
        self.assertAlmostEqual(result["average_precision"], 7 / 12)
        self.assertEqual(result["confusion_matrix"], {"tp": 1, "fp": 1, "fn": 1, "tn": 1})


class HttpTest(TestCase):
    def test_ingest_score_complete_and_measure(self):
        with TemporaryDirectory() as folder:
            database = Path(folder) / "test.sqlite"
            artifact = {
                "categories": {"restaurant_id": [], "zone_id": []},
                "distance_default": 0, "weights": [0] * 5, "intercept": 0, "alert_threshold": 0.5,
            }
            with closing(connect(database)) as db:
                migrate(db)
                with db:
                    db.execute("INSERT INTO model_versions VALUES (?, ?)", ("test", json.dumps(artifact)))
            with ThreadingHTTPServer(("127.0.0.1", 0), handler(database, "test")) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                root = f"http://127.0.0.1:{server.server_port}/v1"

                def request(path, body=None):
                    data = None if body is None else json.dumps(body).encode()
                    headers = {"Content-Type": "application/json"} if data is not None else {}
                    with urlopen(Request(root + path, data=data, headers=headers), timeout=5) as response:
                        return response.status, json.load(response)

                try:
                    for headers, expected in (
                        ({"Content-Type": "text/plain"}, 415),
                        ({"Content-Type": "application/json", "Origin": "https://example.invalid"}, 403),
                        ({"Content-Type": "application/json", "Host": "example.invalid"}, 403),
                    ):
                        rejected = Request(root + "/order-batches", data=b"{}", headers=headers)
                        with self.assertRaises(HTTPError) as caught:
                            urlopen(rejected, timeout=5)
                        with closing(caught.exception) as response:
                            self.assertEqual(response.code, expected)
                    request("/order-batches", {
                        "batch_id": "open", "orders": [order("a", status="open", delivered_at=None)],
                    })
                    path = "/orders/a/delay-predictions"
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        predictions = list(pool.map(lambda _: request(path, {}), range(2)))
                    self.assertEqual(sorted(status for status, _ in predictions), [200, 201])
                    self.assertEqual(predictions[0][1], predictions[1][1])
                    self.assertEqual(predictions[0][1]["data_source"], "unspecified")
                    request("/order-batches", {
                        "batch_id": "close",
                        "orders": [order("a", source_updated_at="2025-01-01T14:00:00Z")],
                    })
                    self.assertEqual(request(path, {}), (200, predictions[0][1]))
                    _, response = request(
                        "/analytics/performance?from=2025-01-01T00:00:00Z&to=2025-01-02T00:00:00Z"
                    )
                    self.assertEqual(response["overall"]["on_time"], 1)
                    self.assertEqual(response["data_source"], "unspecified")
                finally:
                    server.shutdown()
                    thread.join()


class ApiTest(TestCase):
    def test_unusable_artifacts_return_service_unavailable(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            ingest(db, "open", [order("a", status="open", delivered_at=None)])
            with db:
                db.executemany(
                    "INSERT INTO model_versions VALUES (?, ?)",
                    [("malformed", "not json"), ("incomplete", "{}")],
                )
            path = "/v1/orders/a/delay-predictions"
            for body, version in (({}, "malformed"), ({"model_version": "incomplete"}, None)):
                with self.subTest(version=version, body=body):
                    with self.assertRaises(ApiError) as caught:
                        dispatch(db, "POST", path, body, version)
                    self.assertEqual((caught.exception.status, caught.exception.code), (503, "model_unavailable"))
            self.assertEqual(db.execute("SELECT count(*) FROM predictions").fetchone()[0], 0)

    def test_dataset_provenance_across_analytics_and_prediction_replay(self):
        with closing(connect(":memory:")) as db:
            migrate(db)
            ingest(db, "open", [order("a", status="open", delivered_at=None)])
            artifact = {
                "categories": {"restaurant_id": [], "zone_id": []},
                "distance_default": 0, "weights": [0] * 5, "intercept": 0, "alert_threshold": 0.5,
            }
            with db:
                db.execute("INSERT INTO model_versions VALUES (?, ?)", ("test", json.dumps(artifact)))
                db.execute("INSERT INTO dataset_metadata VALUES ('data_source', 'synthetic')")
            path = "/v1/orders/a/delay-predictions"
            status, score = dispatch(db, "POST", path, {}, "test")
            self.assertEqual((status, score["data_source"]), (201, "synthetic"))
            query = "?from=2025-01-01T00:00:00Z&to=2025-01-02T00:00:00Z"
            for resource in ("performance", "delay-drivers"):
                status, metrics = dispatch(db, "GET", f"/v1/analytics/{resource}{query}", {}, "test")
                self.assertEqual((status, metrics["data_source"]), (200, "synthetic"))
            with db:
                db.execute("UPDATE dataset_metadata SET value = 'mixed' WHERE key = 'data_source'")
            self.assertEqual(dispatch(db, "POST", path, {}, "test"), (200, {**score, "data_source": "mixed"}))
