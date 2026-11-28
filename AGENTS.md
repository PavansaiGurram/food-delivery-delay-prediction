# Food Delivery Delay Prediction

Build a reproducible analyst project using Python and SQLite. The deliverables are delivery performance reporting, delay diagnosis, and a placement-time late-risk model. Use seeded synthetic data until real order data is supplied and label synthetic outputs wherever they are presented.

## Shared definitions

- Keep one current row per order and retain the revision history needed to reconstruct what was known at an earlier cutoff.
- Freeze the original promise and placement-time features. An eligible completed delivery is late only when its actual delivery time is strictly after the original promise.
- Base reporting cohorts on placement time. Store timestamps in UTC, use inclusive start and exclusive end boundaries, and convert to the requested reporting timezone for local date and hour groups.
- Reconcile total orders to eligible, open, cancelled, and excluded delivered orders. Reconcile eligible orders to on-time and late orders. Validate each stage independently.
- Use placement-time fields for predictions. Keep later events and actual durations available for diagnosis and label construction.
- Keep SQL, API, and report definitions aligned. Verify affected behavior through its normal entry point with a small, reproducible fixture.

## Reusable workflows

- Use `$delivery-performance-analysis` for KPI reporting and delay diagnosis.
- Use `$delivery-risk-modeling` for feature review, chronological evaluation, and model artifacts.

## Local hooks

The project Codex hooks load a skill-routing reminder at session start and check tracked Git diffs for whitespace errors when a turn ends. To use them, review and trust the project hook definitions in Codex with `/hooks`. Both hooks are advisory and use local Python and Git.
