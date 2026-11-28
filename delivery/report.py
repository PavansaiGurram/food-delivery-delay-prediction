"""Render the shared analytics into an analyst-readable Markdown report."""

from delivery.analytics import STAGES, analyze
from delivery.storage import format_time


def show(value):
    return "—" if value is None else f"{value:.1f}"


def percent(value):
    return "—" if value is None else f"{value:.1%}"


def render(connection, start, end, artifact, timezone_name="UTC"):
    overall = analyze(connection, start, end, timezone_name=timezone_name, drivers=True)["overall"]
    lines = [
        "# Food delivery performance",
        "",
        "**Synthetic demonstration.** The generator controls the patterns described below.",
        "",
        f"Placement cohort: {format_time(start)} through {format_time(end)} (exclusive). "
        f"Local reporting timezone: {timezone_name}.",
        "",
        f"- {overall['total']} stored orders, {overall['eligible']} eligible deliveries, "
        f"{overall['open']} open, {overall['cancelled']} cancelled, "
        f"{overall['excluded_delivered']} excluded deliveries.",
        f"- {overall['on_time']} on-time orders ({percent(overall['on_time_rate'])}) and "
        f"{overall['late']} late orders ({percent(overall['late_rate'])}).",
        f"- Median delivery {show(overall['median_delivery_minutes'])} min, "
        f"P90 {show(overall['p90_delivery_minutes'])} min, "
        f"median lateness among late orders {show(overall['median_minutes_late'])} min.",
        "- Cohort totals cover accepted orders. Batch rejections are available through ingestion results.",
        "",
        "## Where late orders concentrate",
        "",
        "Bars show late rate. † marks groups with fewer than 30 eligible deliveries.",
    ]
    for dimension in ("day", "hour", "zone", "restaurant", "distance_band"):
        groups = analyze(connection, start, end, dimension, timezone_name)["groups"]
        lines.extend([
            "", f"### {dimension.replace('_', ' ').title()}", "",
            "| Group | Orders | Eligible | Late | Late rate |",
            "|---|---:|---:|---:|---|",
        ])
        for key, item in groups.items():
            key = key.replace("|", "\\|") + (" †" if item["low_volume"] else "")
            bar = "█" * round(12 * (item["late_rate"] or 0))
            lines.append(
                f"| {key} | {item['total']} | {item['eligible']} | {item['late']} | "
                f"{percent(item['late_rate'])} {bar} |"
            )
        if dimension in ("zone", "restaurant"):
            ranked = [(key, item) for key, item in groups.items() if not item["low_volume"]]
            if ranked:
                largest, count = max(ranked, key=lambda entry: entry[1]["late"])
                highest, risk = max(ranked, key=lambda entry: entry[1]["late_rate"])
                lines.extend(["", f"{largest} had the most late orders ({count['late']}). "
                              f"{highest} had the highest late rate ({risk['late']}/{risk['eligible']}, "
                              f"{percent(risk['late_rate'])})."])
    lines.extend([
        "", "## Delivery stages", "",
        "| Stage | On-time median (min) | On-time coverage | Late median (min) | Late coverage |",
        "|---|---:|---:|---:|---:|",
    ])
    gaps = []
    for stage, name in zip(STAGES, ("Placement to ready", "Ready to pickup", "Pickup to delivery")):
        on_time = overall["stages"]["on_time"][stage]
        late = overall["stages"]["late"][stage]
        lines.append(
            f"| {name} | {show(on_time['median_minutes'])} | "
            f"{on_time['valid_count']}/{on_time['eligible_count']} | {show(late['median_minutes'])} | "
            f"{late['valid_count']}/{late['eligible_count']} |"
        )
        if on_time["median_minutes"] is not None and late["median_minutes"] is not None:
            gaps.append((late["median_minutes"] - on_time["median_minutes"], name))
    if gaps:
        gap, name = max(gaps)
        lines.extend(["", f"{name} had the largest late-minus-on-time median gap ({gap:+.1f} min). "
                      "On real orders, compare this stage within the same restaurant, hour, and distance band "
                      "and check timestamp coverage before prioritizing an intervention."])
    model, baseline = artifact["test_metrics"], artifact["baseline_test_metrics"]
    lines.extend([
        "", "## Held-out prediction results", "",
        f"Test placements: {artifact['cutoffs']['validation_end']} to {artifact['cutoffs']['test_end']}. "
        f"Outcomes observed through {artifact['cutoffs']['outcome_cutoff']}.", "",
        f"{model['count']} eligible test orders, {percent(model['late_prevalence'])} late. "
        f"Unresolved share of all test placements: {percent(artifact['coverage']['test']['unresolved_share'])}.",
        "", "| Method | Average precision | Threshold | Precision | Recall | TP / FP / FN / TN |",
        "|---|---:|---:|---:|---:|---|",
    ])
    for name, result, threshold in (
        ("Logistic regression", model, artifact["alert_threshold"]),
        ("Constant training prevalence", baseline, artifact["baseline_alert_threshold"]),
    ):
        matrix = result["confusion_matrix"]
        counts = " / ".join(str(matrix[key]) for key in ("tp", "fp", "fn", "tn"))
        ap = result["average_precision"]
        ap_display = "—" if ap is None else f"{ap:.3f}"
        lines.append(f"| {name} | {ap_display} | {threshold:.3f} | "
                     f"{percent(result['precision'])} | {percent(result['recall'])} | {counts} |")
    model_ap, baseline_ap = model["average_precision"], baseline["average_precision"]
    if model_ap is None or baseline_ap is None:
        comparison = "Average precision is undefined because the test cohort contains no late orders."
    else:
        comparison = f"The model changed average precision by {model_ap - baseline_ap:+.3f} versus baseline."
    lines.extend(["", f"{comparison} The model flagged {model['alerts']} test orders "
                  "at the validation-selected threshold. "
                  "Both demonstration thresholds maximize validation F1."])
    return "\n".join(lines) + "\n"
