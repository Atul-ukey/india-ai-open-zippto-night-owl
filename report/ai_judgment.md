# AI judgment and review notes

## Where AI helped

AI-assisted drafting accelerated the pandas cleaning pipeline, experiment summary, answer table, dashboard scaffolding and report layout. It also helped translate the challenge brief into explicit metric definitions and audit outputs.

## How the work was checked

- Reconciled raw status counts, duplicate counts, UTC-stamped rows and test rows against the source bundle.
- Confirmed every cleaned refund row links to a delivered order after removing the `-R` suffix; all 10,005 non-test refund rows matched.
- Converted a sample of legacy UTC timestamps and checked that cross-source duplicate orders resolve to the same IST time.
- Reconciled order and refund totals by city and time band, then computed fixed night-store costs over every calendar night and enabled store in the analysis window.
- Kept the experiment denominator at the assigned-user level and reported confidence intervals, baseline balance and weekly treatment lift.

## One place the AI was wrong

The first pass treated refund IDs as separate unlinked orders because their IDs did not exactly match delivered-order IDs. The source uses an `-R` suffix for refund rows. The pipeline was corrected to strip that suffix, and the final audit shows 10,005 linked refunds and zero unmatched refunds.

## Limits

The report follows the challenge's cost assumptions: 22% goods margin, the provided rider-hour schedule, ₹7 packaging and ₹2,300 per enabled store-night. These are challenge inputs, not independently validated business costs. The experiment's conversion difference is not statistically clear, and the final week shows almost no frequency lift; the early uplift should not be treated as permanent.
