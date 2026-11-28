CREATE TABLE IF NOT EXISTS dataset_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    placed_at INTEGER NOT NULL,
    original_promised_at INTEGER NOT NULL,
    restaurant_id TEXT,
    zone_id TEXT,
    estimated_distance_m INTEGER CHECK (estimated_distance_m >= 0),
    status TEXT NOT NULL CHECK (status IN ('open', 'delivered', 'cancelled')),
    ready_at INTEGER,
    picked_up_at INTEGER,
    delivered_at INTEGER,
    source_updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS orders_placed ON orders (placed_at);
CREATE INDEX IF NOT EXISTS orders_zone_placed ON orders (zone_id, placed_at);

CREATE TABLE IF NOT EXISTS order_revisions (
    revision_id INTEGER PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders,
    observed_at INTEGER NOT NULL,
    status TEXT NOT NULL,
    ready_at INTEGER,
    picked_up_at INTEGER,
    delivered_at INTEGER,
    source_updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS revisions_order_time
    ON order_revisions (order_id, observed_at DESC, revision_id DESC);

CREATE TABLE IF NOT EXISTS ingestion_batches (
    batch_id TEXT PRIMARY KEY,
    payload_hash TEXT NOT NULL,
    received_at INTEGER NOT NULL,
    result_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingestion_rejections (
    batch_id TEXT NOT NULL REFERENCES ingestion_batches,
    row_index INTEGER NOT NULL,
    order_id TEXT,
    reason_code TEXT NOT NULL,
    PRIMARY KEY (batch_id, row_index)
);
CREATE TABLE IF NOT EXISTS model_versions (
    model_version TEXT PRIMARY KEY,
    artifact_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS predictions (
    order_id TEXT NOT NULL REFERENCES orders,
    model_version TEXT NOT NULL REFERENCES model_versions,
    scored_at INTEGER NOT NULL,
    late_probability REAL NOT NULL CHECK (late_probability BETWEEN 0 AND 1),
    alert_threshold REAL NOT NULL CHECK (alert_threshold BETWEEN 0 AND 1),
    PRIMARY KEY (order_id, model_version)
);

CREATE VIEW IF NOT EXISTS delivery_outcomes AS
SELECT *,
    CASE WHEN status = 'delivered' AND original_promised_at >= placed_at
        AND delivered_at >= placed_at THEN delivered_at > original_promised_at END AS is_late,
    CASE WHEN delivered_at >= placed_at
        THEN (delivered_at - placed_at) / 60000000.0 END AS delivery_minutes,
    CASE WHEN delivered_at > original_promised_at
        THEN (delivered_at - original_promised_at) / 60000000.0 END AS minutes_late,
    CASE WHEN ready_at >= placed_at AND ready_at <= delivered_at
        THEN (ready_at - placed_at) / 60000000.0 END AS preparation_minutes,
    CASE WHEN ready_at >= placed_at AND picked_up_at BETWEEN ready_at AND delivered_at
        THEN (picked_up_at - ready_at) / 60000000.0 END AS pickup_wait_minutes,
    CASE WHEN picked_up_at >= placed_at AND delivered_at >= picked_up_at
        THEN (delivered_at - picked_up_at) / 60000000.0 END AS travel_minutes
FROM orders;
