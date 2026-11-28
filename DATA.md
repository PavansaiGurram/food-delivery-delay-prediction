# Data dictionary

## Order records

Batch records are complete snapshots. Send the same placement values on updates and include any previously observed stage timestamps that still apply. Omitting a nullable mutable timestamp clears it on a newer update.

| Field | Type | Meaning |
|---|---|---|
| `order_id` | Required nonblank string | Stable order identifier. |
| `placed_at` | Required timestamp | Order submission time and cohort key. |
| `original_promised_at` | Required timestamp | Customer promise at placement. |
| `restaurant_id`, `zone_id` | Nullable nonblank strings | Placement-time categories. |
| `estimated_distance_m` | Nullable nonnegative integer | Route distance estimate at placement, in meters. |
| `status` | Required enum | `open`, `delivered`, or `cancelled`. |
| `ready_at`, `picked_up_at`, `delivered_at` | Nullable timestamps | Observed delivery-stage events. |
| `source_updated_at` | Required timestamp | Source revision clock. Newer snapshots supersede older snapshots. |

Timestamps use RFC 3339 with an explicit offset and up to six fractional digits. SQLite stores UTC microseconds since the Unix epoch. Each accepted revision also stores the time it was observed. Batch summaries and rejected records retain their batch ID. Predictions link an order to a model version and record its score and threshold.

## Metrics

- Cohorts use an inclusive placement start and exclusive end. The delivery denominator contains completed orders with both the promise and delivery at or after placement. A delivery at the promise is on time.
- Median and P90 delivery time use eligible orders. P90 uses linear interpolation between observed durations. Median lateness uses late orders only. Empty denominators produce JSON null.
- Stage durations require their endpoints in order and within placement and delivery. Coverage divides the valid stage count by the eligible group count for each outcome.
- Distance bands are below 3 km, 3 km through below 6 km, and 6 km or above. Missing segment data appears as `unknown`. Fewer than 30 eligible orders flags a low-volume segment.
- For zone and restaurant groups, identifiers equal to `unknown` or starting with `id:` receive an additional `id:` prefix. For example, the literal identifiers `unknown` and `id:unknown` are grouped as `id:unknown` and `id:id:unknown`, respectively.
- Local hour groups combine each hour of day across dates. UTC is the default timezone. Model hour features use UTC independently of the reporting timezone.

## Model inputs

The model uses UTC placement hour encoded with a sine and cosine, the original promise window, estimated route distance, a distance-missing flag, restaurant, and zone. Missing distances use the training mean. Missing or unseen categories produce zeros for that categorical field. Model artifacts store these fitted mappings, the split cutoffs, coverage, evaluation metrics, and thresholds. Thresholds maximize validation F1, with ties resolved toward the higher threshold.
