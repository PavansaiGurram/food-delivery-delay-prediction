---
name: delivery-performance-analysis
description: Analyze food delivery KPIs, compare order segments, and diagnose where late deliveries accumulate using stage timestamps.
---

1. Establish the placement cohort, reporting timezone, and source. Label synthetic data and report rejected records separately from stored orders.
2. Use the repository's shared eligibility and label definitions. Reconcile order counts before calculating rates, and validate boundaries against before-promise, exactly-at-promise, and after-promise fixtures.
3. Compare late counts and rates by date, local hour, zone, restaurant, and distance band where available. Include sample sizes, flag low-volume segments, and surface missing group values as unknown.
4. Compare median placement-to-ready, ready-to-pickup, and pickup-to-delivery durations for on-time and late groups. Compute each stage independently and show the valid count and coverage in both groups.
5. Report how delays concentrate and which measured stages are associated with them. Tie each finding to a comparison and give a follow-up that could distinguish plausible explanations when the evidence is incomplete.
