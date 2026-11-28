"""Local JSON API for ingestion, predictions, and analytics."""

from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import isfinite
import re
from urllib.parse import parse_qs, unquote, urlsplit

from delivery.analytics import analyze
from delivery.model import CATEGORIES, score
from delivery.storage import Conflict, connect, format_time, ingest, now, parse_time, valid_id


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def prediction(db, order_id, version, default_version):
    selected = default_version if version is None else version
    with db:
        db.execute("BEGIN IMMEDIATE")
        order = db.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if order is None:
            raise ApiError(404, "unknown_order", "The order does not exist.")
        existing = db.execute(
            "SELECT * FROM predictions WHERE order_id = ? AND model_version = ?",
            (order_id, selected),
        ).fetchone()
        if existing is not None:
            return 200, prediction_payload(existing, data_source(db))
        model = db.execute(
            "SELECT artifact_json FROM model_versions WHERE model_version = ?", (selected,)
        ).fetchone()
        if model is None:
            if version is None:
                raise ApiError(503, "model_unavailable", "The serving model is unavailable.")
            raise ApiError(404, "unknown_model", "The requested model version does not exist.")
        if order["status"] != "open":
            raise ApiError(409, "order_closed", "New scores require an open order.")
        if order["original_promised_at"] < order["placed_at"]:
            raise ApiError(422, "invalid_placement", "The promise precedes order placement.")
        probability, threshold = score_artifact(model["artifact_json"], order)
        result = {
            "order_id": order_id, "model_version": selected, "scored_at": now(),
            "late_probability": probability, "alert_threshold": threshold,
        }
        db.execute(
            """INSERT INTO predictions VALUES
               (:order_id, :model_version, :scored_at, :late_probability, :alert_threshold)""", result
        )
        return 201, prediction_payload(result, data_source(db))


def data_source(db):
    row = db.execute("SELECT value FROM dataset_metadata WHERE key = 'data_source'").fetchone()
    value = row["value"] if row is not None else None
    return value if value in ("synthetic", "mixed") else "unspecified"


def score_artifact(value, order):
    try:
        artifact = json.loads(value)
        threshold = artifact["alert_threshold"]
        if not 0 <= threshold <= 1:
            raise ValueError("Alert threshold out of range")
        categories = artifact["categories"]
        if any(
            not isinstance(categories[field], list)
            or any(not isinstance(item, str) for item in categories[field])
            for field in CATEGORIES
        ):
            raise ValueError("Invalid category mapping")
        weights = artifact["weights"]
        if not isinstance(weights, list) or not all(
            isfinite(number) for number in (*weights, artifact["intercept"], artifact["distance_default"])
        ):
            raise ValueError("Invalid model parameters")
        return score(artifact, order), threshold
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise ApiError(503, "model_unavailable", "The requested model artifact cannot be used.") from error


def prediction_payload(row, source):
    return {
        **dict(row), "scored_at": format_time(row["scored_at"]),
        "alert": row["late_probability"] >= row["alert_threshold"],
        "data_source": source,
    }


def dispatch(db, method, target, body, default_version):
    url = urlsplit(target)
    if method == "POST" and url.path == "/v1/order-batches":
        return 200, ingest(db, body.get("batch_id"), body.get("orders"))
    match = re.fullmatch(r"/v1/orders/([^/]+)/delay-predictions", url.path)
    if method == "POST" and match:
        version = body.get("model_version")
        if version is not None and not valid_id(version):
            raise ValueError("invalid_model_version")
        return prediction(db, unquote(match[1]), version, default_version)
    if method == "GET" and url.path in ("/v1/analytics/performance", "/v1/analytics/delay-drivers"):
        params = parse_qs(url.query, keep_blank_values=True)
        allowed = {"from", "to", "group_by", "timezone"}
        if params.keys() - allowed or any(len(values) != 1 for values in params.values()):
            raise ValueError("invalid_query_parameters")
        query = {key: values[0] for key, values in params.items()}
        start, end = parse_time(query.get("from")), parse_time(query.get("to"))
        group = query.get("group_by", "none")
        zone = query.get("timezone", "UTC")
        drivers = url.path.endswith("delay-drivers")
        if drivers and group not in ("none", "hour", "zone", "restaurant", "distance_band"):
            raise ValueError("invalid_delay_driver_group")
        with db:
            db.execute("BEGIN")
            return 200, {
                "from": format_time(start), "to": format_time(end), "timezone": zone, "group_by": group,
                "data_source": data_source(db),
                **analyze(db, start, end, group, zone, drivers=drivers),
            }
    raise ApiError(404, "unknown_route", "The route does not exist.")


def handler(database, model_version):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def route(self, method):
            try:
                self.validate_local_request()
                body = {}
                if method == "POST":
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 <= length <= 5_000_000:
                        raise ApiError(413, "invalid_body_size", "The body exceeds the supported size.")
                    if length:
                        if self.headers.get_content_type() != "application/json":
                            raise ApiError(415, "expected_json_content_type", "Use application/json.")
                        body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise ValueError("expected_json_object")
                with closing(connect(database)) as db:
                    status, payload = dispatch(db, method, self.path, body, model_version)
            except ApiError as error:
                status, payload = error.status, {"code": error.code, "message": str(error)}
            except Conflict as error:
                status, payload = 409, {"code": str(error), "message": "Batch ID already has different content."}
            except (ValueError, UnicodeError) as error:
                code = "invalid_json" if isinstance(error, (json.JSONDecodeError, UnicodeError)) else str(error)
                status, payload = 400, {"code": code, "message": code.replace("_", " ")}
            encoded = json.dumps(payload, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def validate_local_request(self):
            port = self.server.server_port
            hosts = {f"{name}:{port}" for name in ("127.0.0.1", "localhost")}
            if port == 80:
                hosts.update(("127.0.0.1", "localhost"))
            host = self.headers.get("Host", "").lower()
            origin = self.headers.get("Origin")
            if host not in hosts or (origin is not None and origin != f"http://{host}"):
                raise ApiError(403, "local_request_required", "Use the local server address and origin.")

    return Handler


def serve(database, version, host, port):
    with ThreadingHTTPServer((host, port), handler(database, version)) as server:
        print(f"Delivery API on http://{host}:{server.server_port}", flush=True)
        server.serve_forever()
