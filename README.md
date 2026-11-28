# Food Delivery Delay Prediction

Analyze on-time delivery, compare delivery stages, and score late-arrival risk at order placement. The included report uses seeded synthetic orders.

## Run in independently testable steps

Requires Python 3.11 or later. The UTC demo uses the standard library. On systems without an IANA timezone database, install the optional `tzdata` package for named timezone reporting.

1. Run the storage, analytics, model, and API checks.

   ```powershell
   python -m unittest discover -s tests -v
   ```

2. Generate synthetic orders, train and register a model, and write the report.

   ```powershell
   python -m delivery demo --seed 42
   ```

   Open `output/report.md` for trends, segment comparisons, stage coverage, and held-out evaluation. The command also creates `output/demo-42.sqlite` and `output/model.json`. Repeated runs reuse the seeded batches and model version. If you ingest additional batches into the demo database, use a fresh output folder to regenerate a purely synthetic report.

3. Start the local API. Use the model version printed by the demo.

   ```powershell
   $modelVersion = (Get-Content output/model.json -Raw | ConvertFrom-Json).model_version
   python -m delivery serve output/demo-42.sqlite --model-version $modelVersion
   ```

   In a separate PowerShell window, request the same cohort as the report.

   ```powershell
   Invoke-RestMethod 'http://127.0.0.1:8000/v1/analytics/performance?from=2025-01-06T00:00:00Z&to=2025-03-03T00:00:00Z&group_by=zone'
   ```

## Work with supplied order data

Initialize a separate database with `python -m delivery init orders.sqlite`. Use the batch endpoint to import JSON records, then use `python -m delivery train --help` for the required chronological cutoffs and data version. Historical outcomes enter training according to when the system received them. A one-time historical import observes every record at import time. Point-in-time backtesting on such an import requires trusted historical observation timestamps and an import workflow that preserves them.

- [API contract](openapi.json)
- [Data dictionary and metric definitions](DATA.md)
- [SQLite schema](delivery/schema.sql)

The local HTTP server binds to loopback and is intended for a single-machine demonstration. Use `127.0.0.1` or `localhost` with the configured port, and send nonempty POST bodies as `application/json`. The server accepts same-origin browser requests and local command-line clients.
