---
name: delivery-risk-modeling
description: Build or review an order-placement late-delivery model, audit feature availability, evaluate it chronologically, and package a versioned scoring artifact.
---

1. Start with the frozen placement snapshot and list each feature's source and availability. Use realized stage durations and subsequent promise changes only for retrospective analysis. Construct labels from actual delivery and the original promise for eligible completed orders.
2. Use chronological train, validation, and test cohorts by placement time. Reconstruct eligible labels from the revisions available at each fitting or threshold-selection cutoff. Record the cutoff and unresolved share for test outcomes.
3. Fit preprocessing and a simple classifier on training data. Compare with a constant score based on training late prevalence. Select any alert threshold on validation data and document the decision rule.
4. Evaluate on identical held-out orders. Report late prevalence, average precision, precision, recall, and the confusion matrix. If the baseline is evaluated at an operating threshold, select its threshold on validation as well.
5. Package the fitted preprocessing, model, feature schema, data version, cutoffs, threshold, and test metrics. Check that reloading the artifact reproduces fixture scores within a documented tolerance. Label synthetic results and thresholds as demonstrations.
