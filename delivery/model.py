"""Chronological evaluation and a portable logistic-regression artifact."""

from collections import Counter, defaultdict
from itertools import groupby
from math import cos, exp, nextafter, pi, sin
from statistics import mean

from delivery.storage import format_time, from_db, now

FEATURES = ("hour_sin", "hour_cos", "promise_hours", "distance_10km", "distance_missing")
CATEGORIES = ("restaurant_id", "zone_id")


def snapshot(connection, start, end, cutoff):
    return list(connection.execute(
        """SELECT o.*, r.status AS historical_status, r.delivered_at AS historical_delivery
           FROM orders o
           LEFT JOIN order_revisions r ON r.revision_id = (
               SELECT revision_id FROM order_revisions
               WHERE order_id = o.order_id AND observed_at <= ?
               ORDER BY observed_at DESC, revision_id DESC LIMIT 1
           )
           WHERE placed_at >= ? AND placed_at < ?
           ORDER BY placed_at, order_id""", (cutoff, start, end)
    ))


def outcome_kind(row, cutoff):
    status = row["historical_status"]
    if status == "cancelled":
        return "cancelled"
    delivered = row["historical_delivery"]
    if status != "delivered" or delivered is None or delivered > cutoff:
        return "unresolved"
    if min(row["original_promised_at"], delivered) < row["placed_at"]:
        return "excluded_delivered"
    return "eligible"


def labeled(rows, cutoff):
    return [
        (row, int(row["historical_delivery"] > row["original_promised_at"]))
        for row in rows
        if outcome_kind(row, cutoff) == "eligible"
    ]


def vector(row, categories, distance_default):
    moment = from_db(row["placed_at"])
    angle = (moment.hour + moment.minute / 60) * pi / 12
    distance = row["estimated_distance_m"]
    values = [
        sin(angle), cos(angle),
        (row["original_promised_at"] - row["placed_at"]) / 3_600_000_000,
        (distance_default if distance is None else distance) / 10000,
        float(distance is None),
    ]
    for field in CATEGORIES:
        values.extend(float(row[field] == item) for item in categories[field])
    return values


def probability(logit):
    value = 1 / (1 + exp(-max(-40, min(40, logit))))
    return min(value, nextafter(1.0, 0.0))


def score(artifact, row):
    values = vector(row, artifact["categories"], artifact["distance_default"])
    return probability(artifact["intercept"] + sum(
        weight * value for weight, value in zip(artifact["weights"], values, strict=True)
    ))


def fit(records):
    categories = {
        field: sorted({row[field] for row, _ in records if row[field] is not None})
        for field in CATEGORIES
    }
    distances = [row["estimated_distance_m"] for row, _ in records if row["estimated_distance_m"] is not None]
    distance_default = mean(distances) if distances else 0
    samples = [(vector(row, categories, distance_default), label) for row, label in records]
    weights = [0.0] * len(samples[0][0])
    intercept = 0.0
    for _ in range(350):
        gradient = [0.0] * len(weights)
        intercept_gradient = 0.0
        for values, label in samples:
            error = probability(intercept + sum(w * x for w, x in zip(weights, values))) - label
            intercept_gradient += error
            for index, value in enumerate(values):
                gradient[index] += error * value
        intercept -= 0.5 * intercept_gradient / len(samples)
        weights = [
            weight - 0.5 * (change / len(samples) + 0.005 * weight)
            for weight, change in zip(weights, gradient)
        ]
    return {
        "feature_schema_version": 1, "numeric_features": FEATURES, "categories": categories,
        "distance_default": distance_default, "weights": weights, "intercept": intercept,
    }


def evaluate(scored, threshold):
    levels = defaultdict(lambda: [0, 0])
    for value, label in scored:
        levels[value][label] += 1
    positives = sum(label for _, label in scored)
    tp = fp = seen = found = 0
    average_precision = 0.0
    for value, (negatives, hits) in sorted(levels.items(), reverse=True):
        seen += negatives + hits
        found += hits
        if positives:
            average_precision += (hits / positives) * (found / seen)
        if value >= threshold:
            tp += hits
            fp += negatives
    return {
        "count": len(scored), "late_prevalence": positives / len(scored),
        "average_precision": average_precision if positives else None,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / positives if positives else None,
        "confusion_matrix": {"tp": tp, "fp": fp, "fn": positives - tp,
                             "tn": len(scored) - positives - fp},
        "alerts": tp + fp,
    }


def select_threshold(scored):
    positives = sum(label for _, label in scored)
    best = (0.0, 1.0)
    flagged = hits = 0
    for threshold, tied in groupby(sorted(scored, reverse=True), key=lambda item: item[0]):
        for _, label in tied:
            flagged += 1
            hits += label
        best = max(best, (2 * hits / (positives + flagged), threshold))
    return best[1]


def train(connection, start, train_end, validation_end, test_end, outcome_cutoff, data_version):
    if not start < train_end < validation_end < test_end <= outcome_cutoff:
        raise ValueError("invalid_split_boundaries")
    cohorts = [
        (start, train_end, train_end), (train_end, validation_end, validation_end),
        (validation_end, test_end, outcome_cutoff),
    ]
    connection.execute("SAVEPOINT training_snapshot")
    try:
        snapshots = [snapshot(connection, left, right, cutoff) for left, right, cutoff in cohorts]
    finally:
        connection.execute("RELEASE training_snapshot")
    splits = []
    coverage = {}
    for name, (_, _, cutoff), records in zip(("train", "validation", "test"), cohorts, snapshots):
        eligible = labeled(records, cutoff)
        if not eligible:
            raise ValueError(f"{name}_requires_eligible_orders")
        if name == "train" and {label for _, label in eligible} != {0, 1}:
            raise ValueError("train_requires_both_outcomes")
        counts = Counter(outcome_kind(row, cutoff) for row in records)
        coverage[name] = {
            "cohort_orders": len(records), "eligible_orders": counts["eligible"],
            "cancelled_orders": counts["cancelled"],
            "excluded_delivered_orders": counts["excluded_delivered"],
            "unresolved_orders": counts["unresolved"],
            "unresolved_share": counts["unresolved"] / len(records),
        }
        splits.append(eligible)
    training, validation, testing = splits
    artifact = fit(training)
    prevalence = mean(label for _, label in training)
    validation_scores = [(score(artifact, row), label) for row, label in validation]
    threshold = select_threshold(validation_scores)
    baseline_threshold = select_threshold([(prevalence, label) for _, label in validation])
    return {
        **artifact, "trained_at": format_time(now()), "data_version": data_version,
        "cutoffs": {
            "start": format_time(start), "train_end": format_time(train_end),
            "validation_end": format_time(validation_end), "test_end": format_time(test_end),
            "outcome_cutoff": format_time(outcome_cutoff),
        },
        "coverage": coverage, "alert_threshold": threshold,
        "baseline_probability": prevalence, "baseline_alert_threshold": baseline_threshold,
        "test_metrics": evaluate([(score(artifact, row), label) for row, label in testing], threshold),
        "baseline_test_metrics": evaluate([(prevalence, label) for _, label in testing], baseline_threshold),
    }
