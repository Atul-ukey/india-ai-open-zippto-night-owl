# Data-quality audit

## Overview

| Check | Count / value |
|---|---:|
| Raw rows | 340,249 |
| Unique event IDs before deduplication | 336,547 |
| Duplicate extra rows removed | 3,702 |
| Clean delivered orders after test exclusion | 316,981 |
| Test rows before deduplication | 917 |
| Test rows after event deduplication and excluded | 900 |
| Raw UTC-stamped rows converted to IST | 102,224 |
| Raw naive app timestamps treated as IST | 238,025 |
| Timestamp/source-system mismatches | 0 |
| Clean refund rows linked to delivered orders | 10,005 |
| Refund rows without a clean delivered match | 0 |
| Total linked refund GMV (all weeks) | ₹-3,374,553.45 |
| Noncanonical city rows normalized | 57,029 |
| Unknown city rows after normalization | 0 |
| Missing rider-hour cost lookups | 0 |
| Night-enabled stores | 16 |
| Store-nights in cost window | 57 |
| Total night store fixed cost | ₹2,097,600.00 |

## Raw status counts

| Status | Raw rows |
|---|---:|
| DELIVERED | 321,328 |
| REFUNDED | 10,128 |
| CANCELLED | 8,793 |

## Duplicate extra rows by status

| Status | Extra rows removed |
|---|---:|
| CANCELLED | 102 |
| DELIVERED | 3,477 |
| REFUNDED | 123 |

## City spellings before normalization

| Raw spelling | Rows |
|---|---:|
| BLR | 11,501 |
| Bangalore | 11,578 |
| Bengaluru | 80,300 |
| Bombay | 15,687 |
| Gurgaon | 9,228 |
| Gurugram | 42,640 |
| Hyd | 9,035 |
| Hyderabad | 42,111 |
| Mumbai | 72,839 |
| bengaluru  | 11,624 |
| gurugram | 9,088 |
| hyderabad  | 9,041 |
| mumbai | 15,577 |

## Fixes applied

1. Deduplicated one event per `order_id`; where the app and legacy POS contained the same order, preferred the app row. Refund IDs have their own `-R` suffix and remain separate until linked to the base order.
2. Converted `Z`-stamped legacy POS timestamps from UTC to `Asia/Kolkata`; naive app timestamps were interpreted as IST. All raw timestamps agreed with the source-system convention.
3. Mapped city aliases: Bangalore/BLR → Bengaluru; Bombay → Mumbai; Gurgaon → Gurugram; Hyd → Hyderabad. Trimmed whitespace and normalized case. No unknown city remained.
4. Excluded test rows and non-delivered events from delivered-order metrics.
5. Linked negative refund rows by removing `-R`, then assigned each refund to the original delivered order's city and creation time. All clean refunds matched.
6. Looked up rider cost by local order hour and confirmed every clean delivered order had a cost entry.

## Window and fixed-cost treatment

The data window used for night-store overhead is 2026-09-28 through 2026-11-23 IST, inclusive. Each of the 16 night-enabled stores is charged ₹2,300 for each calendar night, including store-nights with no delivered orders.
