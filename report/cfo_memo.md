# CFO memo — Zippto Night Owl

## Decision

Do not scale the night window on the current fully-loaded economics; keep the experiment gated and target operational fixes.

## Evidence

1. Night orders contribute **₹-25.62 per order** after rider, packaging, discounts/refunds and all night-enabled store-nights (including nights with no orders). Day contribution is **₹94.88 per order** under the same variable cost model, with no night-store overhead.
2. Night accounts for **16.89%** of delivered orders since launch. Night AOV is **₹475.08** and the night repeat rate is **85.72%**.
3. Free delivery produced **+14.85%** change in night orders per assigned user vs control (ITT). The conversion difference was **+0.35 percentage points** with 95% CI [-0.43, +1.14] and p=0.377. Treat this as directional if the interval crosses zero.
4. **Hyderabad** is the weakest city on fully-loaded night contribution at **₹-56.49 per order**. See `results/night_city_margin.csv` for the full ranking.
5. The free-delivery order-frequency lift fell from **36.57%** in the first week to **-0.03%** in the last week. The final week is near zero, consistent with a novelty effect fading; conversion did not show a clear lift, so early gains appear to come mainly from repeat frequency.

## Risks and next actions

- The experiment is randomized, but the treatment comparison should be read with user-level confidence intervals and the baseline balance table; AOV is conditional on ordering.
- Contribution depends on the brief's 22% goods margin, rider cost by hour, ₹7 packaging, and ₹2,300 per enabled store-night. Recheck these inputs with Finance before scaling.
- Refunds are attributed to the original delivered order via the `-R` suffix. Any unmatched refunds are listed in `results/data_quality_audit.json`.
- Prioritize city and store-night economics, then rerun the same analysis on the next cohort before opening the full 00:00–04:00 window.