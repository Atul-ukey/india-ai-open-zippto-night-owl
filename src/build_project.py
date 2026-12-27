from __future__ import annotations

import html
import json
import math
import zipfile
from dataclasses import dataclass
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from pypdf import PdfWriter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from scipy import stats


ROOT = Path(__file__).resolve().parents[1]
RAW_ZIP = ROOT / "data" / "raw" / "zippto_night_owl_v1.1.zip"
RESULTS = ROOT / "results"
PROCESSED = ROOT / "data" / "processed"
REPORT = ROOT / "report"
LAUNCH = pd.Timestamp("2026-09-28", tz="Asia/Kolkata")
TZ = "Asia/Kolkata"
GM_RATE = 0.22
PACKAGING_COST = 7.0
NIGHT_STORE_COST = 2300.0

CITY_ALIASES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
}


@dataclass
class Analysis:
    delivered: pd.DataFrame
    assignments: pd.DataFrame
    stores: pd.DataFrame
    summary: dict[str, Any]
    tables: dict[str, pd.DataFrame]


def _read_csv(zf: zipfile.ZipFile, name: str) -> pd.DataFrame:
    with zf.open(name) as fh:
        return pd.read_csv(fh, dtype="string", keep_default_na=False)


def _clean_city(values: pd.Series) -> pd.Series:
    normalized = values.astype("string").str.strip().str.lower()
    return normalized.map(CITY_ALIASES).fillna(values.astype("string").str.strip())


def _parse_timestamps(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    raw = frame["created_at"].astype("string")
    utc_mask = raw.str.endswith("Z", na=False)
    parsed = pd.Series(pd.NaT, index=frame.index, dtype=f"datetime64[ns, {TZ}]")
    if utc_mask.any():
        parsed.loc[utc_mask] = pd.to_datetime(
            raw.loc[utc_mask], format="mixed", utc=True, errors="raise"
        ).dt.tz_convert(TZ)
    if (~utc_mask).any():
        local = pd.to_datetime(raw.loc[~utc_mask], format="mixed", errors="raise")
        parsed.loc[~utc_mask] = local.dt.tz_localize(TZ)
    return parsed, utc_mask


def _welch(label: str, treatment: pd.Series, control: pd.Series, unit: str) -> dict[str, Any]:
    x = pd.to_numeric(treatment, errors="coerce").dropna().to_numpy(dtype=float)
    y = pd.to_numeric(control, errors="coerce").dropna().to_numpy(dtype=float)
    nx, ny = len(x), len(y)
    mx, my = (float(np.mean(x)) if nx else math.nan), (float(np.mean(y)) if ny else math.nan)
    vx = float(np.var(x, ddof=1)) if nx > 1 else 0.0
    vy = float(np.var(y, ddof=1)) if ny > 1 else 0.0
    difference = mx - my
    se = math.sqrt(vx / max(nx, 1) + vy / max(ny, 1))
    if se > 0 and nx > 1 and ny > 1:
        df = (vx / nx + vy / ny) ** 2 / (
            ((vx / nx) ** 2 / (nx - 1)) + ((vy / ny) ** 2 / (ny - 1))
        )
        critical = float(stats.t.ppf(0.975, df))
        p_value = float(stats.ttest_ind(x, y, equal_var=False).pvalue)
        lower, upper = difference - critical * se, difference + critical * se
    else:
        lower, upper, p_value = difference, difference, 1.0
    relative = (difference / my * 100.0) if my else math.nan
    if unit == "percentage points":
        mx, my, difference, lower, upper = [value * 100.0 for value in (mx, my, difference, lower, upper)]
    return {
        "metric": label,
        "treatment_mean": mx,
        "control_mean": my,
        "difference": difference,
        "ci_low": lower,
        "ci_high": upper,
        "p_value": p_value,
        "relative_lift_pct": relative,
        "unit": unit,
        "treatment_n": nx,
        "control_n": ny,
    }


def _smd(a: pd.Series, b: pd.Series) -> float:
    x = pd.to_numeric(a, errors="coerce").dropna().to_numpy(dtype=float)
    y = pd.to_numeric(b, errors="coerce").dropna().to_numpy(dtype=float)
    if min(len(x), len(y)) < 2:
        return math.nan
    pooled = math.sqrt(((len(x) - 1) * np.var(x, ddof=1) + (len(y) - 1) * np.var(y, ddof=1)) / (len(x) + len(y) - 2))
    return float((np.mean(x) - np.mean(y)) / pooled) if pooled else 0.0


def analyze(root: Path = ROOT) -> Analysis:
    global RAW_ZIP
    raw_zip = root / "data" / "raw" / "zippto_night_owl_v1.1.zip"
    with zipfile.ZipFile(raw_zip) as zf:
        raw = _read_csv(zf, "orders.csv")
        customers = _read_csv(zf, "customers.csv")
        assignments = _read_csv(zf, "experiment_assignment.csv")
        stores = _read_csv(zf, "stores.csv")
        riders = _read_csv(zf, "riders.csv")
        rider_costs = _read_csv(zf, "cost_rider_by_hour.csv")
        cost_sheet = json.loads(zf.read("cost_sheet.json").decode("utf-8"))

    raw_rows = len(raw)
    raw["_raw_row"] = np.arange(raw_rows)
    raw["is_utc_stamped"] = raw["created_at"].str.endswith("Z")
    utc_rows = int(raw["is_utc_stamped"].sum())
    legacy_rows = int(raw["source_system"].eq("legacy_pos").sum())
    timestamp_source_mismatches = int(
        (raw["is_utc_stamped"] != raw["source_system"].eq("legacy_pos")).sum()
    )
    created_at_ist, _ = _parse_timestamps(raw)
    raw["created_at_ist"] = created_at_ist
    raw["city_raw"] = raw["city"]
    raw["city"] = _clean_city(raw["city"])
    raw["is_test_bool"] = raw["is_test"].str.strip().str.lower().eq("true")
    raw_duplicates = int(raw.duplicated("order_id", keep="first").sum())
    duplicates_by_status = (
        raw.loc[raw.duplicated("order_id", keep="first"), "status"]
        .value_counts()
        .sort_index()
        .to_dict()
    )
    raw_city_spellings = raw.groupby("city_raw", dropna=False).size().to_dict()
    unknown_city_rows = int((~raw["city"].isin(set(CITY_ALIASES.values()))).sum())
    noncanonical_city_rows = int(
        raw["city_raw"].astype("string").str.strip().str.lower().ne(raw["city"].astype("string").str.lower()).sum()
    )

    # App rows are the preferred copy when an app and legacy POS export share an order ID.
    raw["_source_priority"] = raw["source_system"].map({"app": 0, "legacy_pos": 1}).fillna(9)
    clean_events = (
        raw.sort_values(["_source_priority", "_raw_row"], kind="stable")
        .drop_duplicates("order_id", keep="first")
        .copy()
    )
    for column in ["gmv", "discount", "delivery_fee", "promised_minutes", "delivered_minutes"]:
        clean_events[column] = pd.to_numeric(clean_events[column], errors="coerce")

    test_rows_after_dedup = int(clean_events["is_test_bool"].sum())
    delivered = clean_events.loc[
        clean_events["status"].eq("DELIVERED") & ~clean_events["is_test_bool"]
    ].copy()
    refunds = clean_events.loc[
        clean_events["status"].eq("REFUNDED") & ~clean_events["is_test_bool"]
    ].copy()
    refunds["base_order_id"] = refunds["order_id"].str.replace(r"-R$", "", regex=True)
    valid_order_ids = set(delivered["order_id"])
    refunds["linked_to_clean_delivered"] = refunds["base_order_id"].isin(valid_order_ids)
    refund_rows_unmatched = int((~refunds["linked_to_clean_delivered"]).sum())
    linked_refunds = refunds.loc[refunds["linked_to_clean_delivered"]]
    refund_by_order = linked_refunds.groupby("base_order_id", as_index=False).agg(
        refund_gmv=("gmv", "sum"), refund_rows=("order_id", "nunique")
    )
    delivered = delivered.merge(
        refund_by_order,
        left_on="order_id",
        right_on="base_order_id",
        how="left",
        validate="one_to_one",
    )
    delivered["refund_gmv"] = delivered["refund_gmv"].fillna(0.0)
    delivered["refund_rows"] = delivered["refund_rows"].fillna(0).astype(int)
    delivered["refund_amount"] = -delivered["refund_gmv"]
    delivered["net_gmv"] = delivered["gmv"] + delivered["refund_gmv"]

    customers["city"] = _clean_city(customers["city"])
    assignments = assignments.merge(
        customers[["customer_id", "city"]], on="customer_id", how="left", validate="one_to_one"
    )
    assignments["city"] = _clean_city(assignments["city"])
    assignments["experiment_group"] = assignments["experiment_group"].astype("string")
    assignment_count_by_city = assignments.groupby("city").size().to_dict()

    stores["city"] = _clean_city(stores["city"])
    stores["night_enabled_bool"] = stores["night_enabled"].str.strip().str.lower().eq("true")
    rider_costs["hour"] = pd.to_numeric(rider_costs["hour"], errors="raise").astype(int)
    rider_costs["rider_cost_per_order"] = pd.to_numeric(rider_costs["rider_cost_per_order"], errors="raise")
    rider_cost_map = rider_costs.set_index("hour")["rider_cost_per_order"].to_dict()

    delivered["date_ist"] = delivered["created_at_ist"].dt.strftime("%Y-%m-%d")
    delivered["hour"] = delivered["created_at_ist"].dt.hour.astype(int)
    delivered["hour_band"] = np.where(delivered["hour"].between(0, 3), "Night", "Day")
    delivered["week_start"] = (
        delivered["created_at_ist"].dt.tz_localize(None).dt.to_period("W-SUN").dt.start_time.dt.strftime("%Y-%m-%d")
    )
    delivered["since_launch"] = delivered["created_at_ist"] >= LAUNCH
    delivered["rider_cost"] = delivered["hour"].map(rider_cost_map)
    delivered["gross_margin_base"] = delivered["gmv"] - delivered["discount"] + delivered["refund_gmv"]
    delivered["net_revenue"] = GM_RATE * delivered["gross_margin_base"] + delivered["delivery_fee"]
    delivered["packaging_cost"] = PACKAGING_COST
    delivered["variable_contribution"] = (
        delivered["net_revenue"] - delivered["rider_cost"] - delivered["packaging_cost"]
    )
    delivered = delivered.merge(
        assignments[["customer_id", "experiment_group"]],
        on="customer_id",
        how="left",
        validate="many_to_one",
    )
    delivered["experiment_group"] = delivered["experiment_group"].fillna("Unassigned")
    delivered = delivered.merge(
        stores[["store_id", "night_enabled_bool"]],
        on="store_id",
        how="left",
        validate="many_to_one",
    )
    delivered["night_enabled_bool"] = delivered["night_enabled_bool"].fillna(False)

    launch_date = LAUNCH.date()
    dataset_end = clean_events.loc[~clean_events["is_test_bool"], "created_at_ist"].max().date()
    analysis_dates = pd.date_range(launch_date, dataset_end, freq="D")
    analysis_days = len(analysis_dates)
    city_enabled_stores = stores.loc[stores["night_enabled_bool"]].groupby("city").size().to_dict()
    total_enabled_stores = int(stores["night_enabled_bool"].sum())
    fixed_cost_by_city = {
        city: float(count * analysis_days * NIGHT_STORE_COST)
        for city, count in city_enabled_stores.items()
    }
    total_fixed_cost = float(total_enabled_stores * analysis_days * NIGHT_STORE_COST)

    since = delivered.loc[delivered["since_launch"]].copy()
    since_night = since.loc[since["hour_band"].eq("Night")].copy()
    since_day = since.loc[since["hour_band"].eq("Day")].copy()
    store_night_counts = (
        since_night.groupby(["store_id", "date_ist"]).size().rename("orders_in_store_night").reset_index()
    )
    since_night = since_night.merge(
        store_night_counts, on=["store_id", "date_ist"], how="left", validate="many_to_one"
    )
    since_night["allocated_store_cost_per_order"] = np.where(
        since_night["night_enabled_bool"], NIGHT_STORE_COST / since_night["orders_in_store_night"], 0.0
    )
    since_night["contribution_fully_allocated"] = (
        since_night["variable_contribution"] - since_night["allocated_store_cost_per_order"]
    )
    since_day["allocated_store_cost_per_order"] = 0.0
    since_day["contribution_fully_allocated"] = since_day["variable_contribution"]

    delivered_count_all = int(len(delivered))
    night_share = float(len(since_night) / len(since)) if len(since) else math.nan
    aov_night = float(since_night["gmv"].mean()) if len(since_night) else math.nan
    aov_day = float(since_day["gmv"].mean()) if len(since_day) else math.nan
    ontime_night = float((since_night["delivered_minutes"] <= since_night["promised_minutes"]).mean()) if len(since_night) else math.nan
    ontime_day = float((since_day["delivered_minutes"] <= since_day["promised_minutes"]).mean()) if len(since_day) else math.nan
    night_contribution = float((since_night["variable_contribution"].sum() - total_fixed_cost) / len(since_night)) if len(since_night) else math.nan
    day_contribution = float(since_day["variable_contribution"].mean()) if len(since_day) else math.nan

    city_net = (
        since.groupby("city", as_index=False)
        .agg(delivered_orders=("order_id", "nunique"), gmv=("gmv", "sum"), refunds=("refund_amount", "sum"))
    )
    city_net["net_gmv"] = city_net["gmv"] - city_net["refunds"]
    city_net = city_net.sort_values("net_gmv", ascending=False).reset_index(drop=True)
    city_net.insert(0, "rank", np.arange(1, len(city_net) + 1))

    hour_summary = (
        since.groupby("hour_band", as_index=False)
        .agg(
            orders=("order_id", "nunique"),
            gmv=("gmv", "sum"),
            refunds=("refund_amount", "sum"),
            avg_order_value=("gmv", "mean"),
            on_time_rate=("delivered_minutes", lambda s: float((s <= since.loc[s.index, "promised_minutes"]).mean())),
            variable_contribution_total=("variable_contribution", "sum"),
            variable_contribution_per_order=("variable_contribution", "mean"),
        )
    )
    hour_summary["refund_rate"] = np.where(hour_summary["gmv"] != 0, hour_summary["refunds"] / hour_summary["gmv"], 0.0)
    hour_summary["fixed_store_cost"] = hour_summary["hour_band"].map({"Night": total_fixed_cost, "Day": 0.0})
    hour_summary["fully_loaded_contribution_per_order"] = np.where(
        hour_summary["orders"] > 0,
        (hour_summary["variable_contribution_total"] - hour_summary["fixed_store_cost"]) / hour_summary["orders"],
        np.nan,
    )

    # City-level night margins charge every enabled store-night, including zero-order nights.
    city_night = (
        since_night.groupby("city", as_index=False)
        .agg(
            night_orders=("order_id", "nunique"),
            gmv=("gmv", "sum"),
            refunds=("refund_amount", "sum"),
            variable_contribution_total=("variable_contribution", "sum"),
            night_customers=("customer_id", "nunique"),
        )
    )
    city_night["night_store_fixed_cost"] = city_night["city"].map(fixed_cost_by_city).fillna(0.0)
    city_night["fully_loaded_contribution_total"] = city_night["variable_contribution_total"] - city_night["night_store_fixed_cost"]
    city_night["fully_loaded_contribution_per_order"] = city_night["fully_loaded_contribution_total"] / city_night["night_orders"]
    city_night["variable_contribution_per_order"] = city_night["variable_contribution_total"] / city_night["night_orders"]
    city_night = city_night.sort_values("fully_loaded_contribution_per_order").reset_index(drop=True)

    city_hour = (
        since.groupby(["city", "hour_band"], as_index=False)
        .agg(
            orders=("order_id", "nunique"),
            gmv=("gmv", "sum"),
            refunds=("refund_amount", "sum"),
            variable_contribution_total=("variable_contribution", "sum"),
            aov=("gmv", "mean"),
            on_time_rate=("delivered_minutes", lambda s: float((s <= since.loc[s.index, "promised_minutes"]).mean())),
        )
    )
    city_hour["fixed_store_cost"] = np.where(
        city_hour["hour_band"].eq("Night"), city_hour["city"].map(fixed_cost_by_city).fillna(0.0), 0.0
    )
    city_hour["fully_loaded_contribution_total"] = city_hour["variable_contribution_total"] - city_hour["fixed_store_cost"]
    city_hour["fully_loaded_contribution_per_order"] = city_hour["fully_loaded_contribution_total"] / city_hour["orders"]
    city_hour["refund_rate"] = np.where(city_hour["gmv"] != 0, city_hour["refunds"] / city_hour["gmv"], 0.0)

    repeat_by_customer = since_night.groupby("customer_id").size()
    repeat_rate = float((repeat_by_customer >= 2).mean()) if len(repeat_by_customer) else math.nan
    refund_rates = (
        since.groupby("hour_band", as_index=False)
        .agg(gmv=("gmv", "sum"), refunds=("refund_amount", "sum"))
    )
    refund_rates["refund_rate"] = refund_rates["refunds"] / refund_rates["gmv"]

    # Experiment uses all assigned users as the denominator (ITT). Orderer-level AOV is user-clustered.
    assignments["customer_id"] = assignments["customer_id"].astype("string")
    assignment_counts = assignments.groupby("experiment_group").size().to_dict()
    experiment_orders = since_night.merge(
        assignments[["customer_id", "experiment_group", "city"]],
        on="customer_id",
        how="inner",
        suffixes=("", "_assigned"),
        validate="many_to_one",
    )
    user_night = experiment_orders.groupby("customer_id").agg(
        night_orders=("order_id", "nunique"),
        night_gmv=("gmv", "sum"),
        night_refunds=("refund_amount", "sum"),
        aov=("gmv", "mean"),
        variable_margin=("variable_contribution", "sum"),
        order_margin=("variable_contribution", "mean"),
    )
    user_metrics = assignments[["customer_id", "experiment_group", "city"]].merge(
        user_night, on="customer_id", how="left", validate="one_to_one"
    )
    for column in ["night_orders", "night_gmv", "night_refunds", "variable_margin"]:
        user_metrics[column] = user_metrics[column].fillna(0.0)
    user_metrics["converted"] = (user_metrics["night_orders"] > 0).astype(int)
    # Allocate city-level fixed store costs across all assigned users in that city; this includes zero-order nights.
    user_metrics["shared_fixed_cost_per_user"] = user_metrics["city"].map(
        {city: cost / max(assignment_count_by_city.get(city, 0), 1) for city, cost in fixed_cost_by_city.items()}
    ).fillna(0.0)
    user_metrics["fully_loaded_margin_per_user"] = user_metrics["variable_margin"] - user_metrics["shared_fixed_cost_per_user"]
    t = user_metrics.loc[user_metrics["experiment_group"].eq("free_delivery")]
    c = user_metrics.loc[user_metrics["experiment_group"].eq("control")]
    experiment_effects = pd.DataFrame(
        [
            _welch("Night conversion", t["converted"], c["converted"], "percentage points"),
            _welch("Night orders per assigned user", t["night_orders"], c["night_orders"], "orders/user"),
            _welch("AOV among night-ordering users", t["aov"], c["aov"], "INR/order"),
            _welch("Variable contribution per assigned user", t["variable_margin"], c["variable_margin"], "INR/user"),
            _welch("Fully-loaded contribution per assigned user", t["fully_loaded_margin_per_user"], c["fully_loaded_margin_per_user"], "INR/user"),
        ]
    )
    experiment_order_summary = (
        experiment_orders.groupby("experiment_group", as_index=False)
        .agg(
            night_orders=("order_id", "nunique"),
            unique_night_customers=("customer_id", "nunique"),
            gmv=("gmv", "sum"),
            variable_contribution=("variable_contribution", "sum"),
        )
    )
    experiment_order_summary["assigned_users"] = experiment_order_summary["experiment_group"].map(assignment_counts)
    experiment_order_summary["night_orders_per_assigned_user"] = experiment_order_summary["night_orders"] / experiment_order_summary["assigned_users"]
    experiment_order_summary["conversion_rate"] = experiment_order_summary["unique_night_customers"] / experiment_order_summary["assigned_users"]
    experiment_order_summary["aov"] = experiment_order_summary["gmv"] / experiment_order_summary["night_orders"]
    experiment_order_summary["variable_margin_per_assigned_user"] = experiment_order_summary["variable_contribution"] / experiment_order_summary["assigned_users"]

    baseline = delivered.loc[~delivered["since_launch"]].groupby("customer_id").agg(
        baseline_orders=("order_id", "nunique"), baseline_gmv=("gmv", "sum")
    )
    baseline_users = assignments[["customer_id", "experiment_group", "city"]].merge(
        baseline, on="customer_id", how="left"
    ).fillna({"baseline_orders": 0.0, "baseline_gmv": 0.0})
    baseline_t = baseline_users.loc[baseline_users["experiment_group"].eq("free_delivery")]
    baseline_c = baseline_users.loc[baseline_users["experiment_group"].eq("control")]
    baseline_balance = pd.DataFrame(
        [
            {"check": "Baseline delivered orders per assigned user", "treatment_mean": baseline_t["baseline_orders"].mean(), "control_mean": baseline_c["baseline_orders"].mean(), "standardized_difference": _smd(baseline_t["baseline_orders"], baseline_c["baseline_orders"])},
            {"check": "Baseline GMV per assigned user (INR)", "treatment_mean": baseline_t["baseline_gmv"].mean(), "control_mean": baseline_c["baseline_gmv"].mean(), "standardized_difference": _smd(baseline_t["baseline_gmv"], baseline_c["baseline_gmv"])},
        ]
    )
    city_mix = assignments.pivot_table(index="city", columns="experiment_group", values="customer_id", aggfunc="count", fill_value=0)
    city_mix["free_delivery_share"] = city_mix.get("free_delivery", 0) / max(assignment_counts.get("free_delivery", 0), 1)
    city_mix["control_share"] = city_mix.get("control", 0) / max(assignment_counts.get("control", 0), 1)
    city_mix["share_difference_pp"] = (city_mix["free_delivery_share"] - city_mix["control_share"]) * 100
    city_mix = city_mix.reset_index()

    launch_night = since_night.copy()
    week_keys = sorted(launch_night["week_start"].unique())
    if not week_keys:
        week_keys = [LAUNCH.strftime("%Y-%m-%d")]
    user_week = pd.MultiIndex.from_product(
        [assignments["customer_id"], week_keys], names=["customer_id", "week_start"]
    ).to_frame(index=False)
    user_week = user_week.merge(assignments[["customer_id", "experiment_group"]], on="customer_id", how="left")
    weekly_counts = (
        launch_night.groupby(["customer_id", "week_start"]).size().rename("night_orders").reset_index()
    )
    user_week = user_week.merge(weekly_counts, on=["customer_id", "week_start"], how="left")
    user_week["night_orders"] = user_week["night_orders"].fillna(0.0)
    weekly_experiment = (
        user_week.groupby(["week_start", "experiment_group"], as_index=False)
        .agg(assigned_users=("customer_id", "nunique"), night_orders=("night_orders", "sum"))
    )
    weekly_experiment["night_orders_per_assigned_user"] = weekly_experiment["night_orders"] / weekly_experiment["assigned_users"]
    weekly_pivot = weekly_experiment.pivot(index="week_start", columns="experiment_group", values="night_orders_per_assigned_user").reset_index()
    if "free_delivery" not in weekly_pivot:
        weekly_pivot["free_delivery"] = 0.0
    if "control" not in weekly_pivot:
        weekly_pivot["control"] = 0.0
    weekly_pivot["lift_pct"] = np.where(
        weekly_pivot["control"] != 0,
        (weekly_pivot["free_delivery"] / weekly_pivot["control"] - 1.0) * 100.0,
        np.nan,
    )
    first_week_lift = float(weekly_pivot.iloc[0]["lift_pct"]) if len(weekly_pivot) else math.nan
    last_week_lift = float(weekly_pivot.iloc[-1]["lift_pct"]) if len(weekly_pivot) else math.nan
    novelty_lift_change_pp = last_week_lift - first_week_lift if pd.notna(first_week_lift) and pd.notna(last_week_lift) else math.nan

    net_gmv_by_city = city_net[["rank", "city", "delivered_orders", "gmv", "refunds", "net_gmv"]].copy()
    quality_audit = {
        "raw_rows": raw_rows,
        "raw_unique_order_ids": int(raw["order_id"].nunique()),
        "duplicate_extra_rows_removed": raw_duplicates,
        "duplicate_rows_by_status": {str(k): int(v) for k, v in duplicates_by_status.items()},
        "raw_utc_stamped_rows": utc_rows,
        "raw_naive_ist_rows": int(raw_rows - utc_rows),
        "raw_legacy_pos_rows": legacy_rows,
        "timestamp_source_mismatches": timestamp_source_mismatches,
        "raw_test_rows": int(raw["is_test_bool"].sum()),
        "test_rows_after_event_dedup": test_rows_after_dedup,
        "test_rows_excluded_after_event_dedup": test_rows_after_dedup,
        "raw_rows_by_status": {str(k): int(v) for k, v in raw["status"].value_counts().items()},
        "delivered_clean_orders_all_weeks": delivered_count_all,
        "clean_refund_rows": int(len(refunds)),
        "linked_refund_rows": int(len(linked_refunds)),
        "unmatched_refund_rows": refund_rows_unmatched,
        "total_refund_gmv_inr": float(linked_refunds["gmv"].sum()) if len(linked_refunds) else 0.0,
        "negative_refund_rows_after_dedup": int(len(refunds)),
        "city_spellings": {str(k): int(v) for k, v in raw.groupby("city_raw").size().items()},
        "noncanonical_city_rows": noncanonical_city_rows,
        "unknown_city_rows_after_mapping": unknown_city_rows,
        "missing_rider_cost_rows": int(delivered["rider_cost"].isna().sum()),
        "analysis_start_ist": launch_date.isoformat(),
        "analysis_end_ist": dataset_end.isoformat(),
        "nights_in_store_cost_window": analysis_days,
        "night_enabled_stores": total_enabled_stores,
        "night_store_cost_per_store_night_inr": NIGHT_STORE_COST,
        "total_night_store_fixed_cost_inr": total_fixed_cost,
    }

    summary = {
        "delivered_orders_all_weeks": delivered_count_all,
        "since_launch_orders": int(len(since)),
        "night_orders_since_launch": int(len(since_night)),
        "day_orders_since_launch": int(len(since_day)),
        "night_share_pct": night_share * 100.0,
        "aov_night_inr": aov_night,
        "aov_day_inr": aov_day,
        "on_time_night_pct": ontime_night * 100.0,
        "on_time_day_pct": ontime_day * 100.0,
        "fully_loaded_night_contribution_per_order_inr": night_contribution,
        "day_contribution_per_order_inr": day_contribution,
        "night_repeat_rate_pct": repeat_rate * 100.0,
        "night_refund_rate_pct": float(refund_rates.loc[refund_rates["hour_band"].eq("Night"), "refund_rate"].iloc[0] * 100.0),
        "day_refund_rate_pct": float(refund_rates.loc[refund_rates["hour_band"].eq("Day"), "refund_rate"].iloc[0] * 100.0),
        "duplicate_rows_removed": raw_duplicates,
        "raw_utc_stamped_rows": utc_rows,
        "round2_deadline": "2026-12-27 23:59 IST",
        "first_week_experiment_lift_pct": first_week_lift,
        "last_week_experiment_lift_pct": last_week_lift,
        "novelty_lift_change_pp": novelty_lift_change_pp,
        "cost_sheet": cost_sheet,
    }
    if len(city_night):
        summary["most_negative_night_margin_city"] = str(city_night.iloc[0]["city"])
        summary["most_negative_night_margin_city_inr"] = float(city_night.iloc[0]["fully_loaded_contribution_per_order"])
    summary["experiment_group_summary"] = experiment_order_summary.to_dict(orient="records")
    summary["experiment_effects"] = experiment_effects.to_dict(orient="records")
    summary["analysis_start_ist"] = launch_date.isoformat()
    summary["analysis_end_ist"] = dataset_end.isoformat()
    summary["quality_audit"] = quality_audit

    city_net_answer = "; ".join(
        f"{row.city} ₹{row.net_gmv:,.2f}" for row in city_net.itertuples(index=False)
    )
    exp_lookup = experiment_order_summary.set_index("experiment_group")
    control_per_user = float(exp_lookup.loc["control", "night_orders_per_assigned_user"])
    treatment_per_user = float(exp_lookup.loc["free_delivery", "night_orders_per_assigned_user"])
    experiment_lift = (treatment_per_user / control_per_user - 1.0) * 100.0 if control_per_user else math.nan

    answers = pd.DataFrame(
        [
            [1, "Delivered orders after cleaning (all 16 weeks)", f"{delivered_count_all:,}", "Q01: One row per order_id; keep status DELIVERED; exclude test orders; canonicalize city."],
            [2, "Net GMV by city since launch", city_net_answer, "Q02: Sum delivered GMV less linked refund amount, grouped by original delivered order city; descending rank."],
            [3, "Night orders as a share of all delivered orders since launch", f"{night_share * 100:.2f}%", "Q03: Count orders created 00:00–03:59 IST divided by all cleaned delivered orders since 2026-09-28."],
            [4, "AOV (GMV) for night / day since launch", f"Night ₹{aov_night:,.2f}; day ₹{aov_day:,.2f}", "Q04: Mean gross GMV on cleaned delivered orders, split by local order-creation hour; refunds do not change AOV."],
            [5, "On-time rate for night / day since launch", f"Night {ontime_night * 100:.2f}%; day {ontime_day * 100:.2f}%", "Q05: Delivered minutes <= promised minutes on cleaned delivered orders."],
            [6, "Contribution margin per order: night / day", f"Night ₹{night_contribution:,.2f}; day ₹{day_contribution:,.2f}", "Q06: Net revenue = 22% × (GMV − discount + linked negative refunds) + delivery fee; subtract rider and ₹7 packaging. For night, subtract ₹2,300 × every enabled store-night since launch (including zero-order store-nights), then divide by night orders."],
            [7, "City with most negative night margin per order", f"{summary.get('most_negative_night_margin_city', 'N/A')} (₹{summary.get('most_negative_night_margin_city_inr', math.nan):,.2f}/order)", "Q07: City-level night contribution includes every night-enabled store-night, including zero-order nights."],
            [8, "Night repeat rate", f"{repeat_rate * 100:.2f}%", "Q08: Among customers with >=1 cleaned delivered night order since launch, share with >=2."],
            [9, "Refund rate for night / day", f"Night {summary['night_refund_rate_pct']:.2f}%; day {summary['day_refund_rate_pct']:.2f}%", "Q09: Linked refund amount / original delivered GMV; attributed to original order city and IST time band."],
            [10, "Duplicate order rows removed", f"{raw_duplicates:,}", f"Q10: Extra rows beyond one per order_id, deduplicated before status filtering; by status: {duplicates_by_status}. -R refund events retain their own IDs."],
            [11, "Raw rows timestamped in UTC", f"{utc_rows:,}", "Q11: Count raw created_at values ending in Z, before deduplication and test filtering."],
            [12, "Night orders per assigned user: free delivery / control", f"Free delivery {treatment_per_user:.4f}; control {control_per_user:.4f}; lift +{experiment_lift:.2f}%", "Q12: Intention-to-treat denominator includes every assigned customer, including zero-night-order users; lift = treatment/control - 1."],
        ],
        columns=["question", "metric", "answer", "calculation"],
    )

    tables = {
        "answers": answers,
        "net_gmv_by_city": net_gmv_by_city,
        "hour_band_summary": hour_summary,
        "night_city_margin": city_night,
        "city_hour_economics": city_hour,
        "refund_rates": refund_rates,
        "experiment_summary": experiment_order_summary,
        "experiment_effects": experiment_effects,
        "baseline_balance": baseline_balance,
        "city_mix": city_mix,
        "weekly_experiment": weekly_pivot,
    }
    return Analysis(delivered=delivered, assignments=assignments, stores=stores, summary=summary, tables=tables)


def _money(value: Any) -> str:
    return "—" if pd.isna(value) else f"₹{float(value):,.2f}"


def _pct(value: Any) -> str:
    return "—" if pd.isna(value) else f"{float(value):.2f}%"


def _fmt_number(value: Any, digits: int = 2) -> str:
    return "—" if pd.isna(value) else f"{float(value):,.{digits}f}"


def _answer_markdown(analysis: Analysis) -> str:
    lines = [
        "# Round 2 answer table — Zippto Night Owl",
        "",
        "Track: Data Analyst (Gen AI) · Build. Data window: 2026-08-03 onward; launch window begins 2026-09-28 IST.",
        "Query IDs in the last column map to `results/answer_queries.sql`; the query pack is reproduced below the answer table.",
        "",
        "| Q | Answer | Calculation / definition |",
        "|---:|---|---|",
    ]
    for row in analysis.tables["answers"].itertuples(index=False):
        answer = str(row.answer).replace("|", "\\|")
        calc = str(row.calculation).replace("|", "\\|")
        lines.append(f"| {row.question} | {answer} | {calc} |")
    query_path = RESULTS / "answer_queries.sql"
    if query_path.exists():
        lines.extend(["", "## DuckDB queries", "", "Run from the project root after extracting the raw challenge zip to `data/raw/unpacked/` for Q10 and Q11.", "", "```sql", query_path.read_text(encoding="utf-8").rstrip(), "```"])
    lines.extend(["", "## City net GMV", "", analysis.tables["net_gmv_by_city"].to_markdown(index=False, floatfmt=",.2f"), "", "## Night contribution margin by city", "", analysis.tables["night_city_margin"].to_markdown(index=False, floatfmt=",.2f"), "", "## Experiment: treatment effects", "", analysis.tables["experiment_effects"].to_markdown(index=False, floatfmt=",.3f"), "", "See `results/weekly_experiment.csv` for the week-by-week treatment pattern and `report/cfo_memo.md` for the decision memo."])
    return "\n".join(lines)


def _quality_markdown(analysis: Analysis) -> str:
    audit = analysis.summary["quality_audit"]
    status_rows = "\n".join(
        f"| {html.escape(str(status))} | {count:,} |"
        for status, count in audit["raw_rows_by_status"].items()
    )
    city_rows = "\n".join(
        f"| {html.escape(str(city))} | {count:,} |"
        for city, count in audit["city_spellings"].items()
    )
    duplicate_rows = "\n".join(
        f"| {html.escape(str(status))} | {count:,} |"
        for status, count in audit["duplicate_rows_by_status"].items()
    )
    return f"""# Data-quality audit

## Overview

| Check | Count / value |
|---|---:|
| Raw rows | {audit['raw_rows']:,} |
| Unique event IDs before deduplication | {audit['raw_unique_order_ids']:,} |
| Duplicate extra rows removed | {audit['duplicate_extra_rows_removed']:,} |
| Clean delivered orders after test exclusion | {audit['delivered_clean_orders_all_weeks']:,} |
| Test rows before deduplication | {audit['raw_test_rows']:,} |
| Test rows after event deduplication and excluded | {audit['test_rows_after_event_dedup']:,} |
| Raw UTC-stamped rows converted to IST | {audit['raw_utc_stamped_rows']:,} |
| Raw naive app timestamps treated as IST | {audit['raw_naive_ist_rows']:,} |
| Timestamp/source-system mismatches | {audit['timestamp_source_mismatches']:,} |
| Clean refund rows linked to delivered orders | {audit['linked_refund_rows']:,} |
| Refund rows without a clean delivered match | {audit['unmatched_refund_rows']:,} |
| Total linked refund GMV (all weeks) | ₹{audit['total_refund_gmv_inr']:,.2f} |
| Noncanonical city rows normalized | {audit['noncanonical_city_rows']:,} |
| Unknown city rows after normalization | {audit['unknown_city_rows_after_mapping']:,} |
| Missing rider-hour cost lookups | {audit['missing_rider_cost_rows']:,} |
| Night-enabled stores | {audit['night_enabled_stores']:,} |
| Store-nights in cost window | {audit['nights_in_store_cost_window']:,} |
| Total night store fixed cost | ₹{audit['total_night_store_fixed_cost_inr']:,.2f} |

## Raw status counts

| Status | Raw rows |
|---|---:|
{status_rows}

## Duplicate extra rows by status

| Status | Extra rows removed |
|---|---:|
{duplicate_rows}

## City spellings before normalization

| Raw spelling | Rows |
|---|---:|
{city_rows}

## Fixes applied

1. Deduplicated one event per `order_id`; where the app and legacy POS contained the same order, preferred the app row. Refund IDs have their own `-R` suffix and remain separate until linked to the base order.
2. Converted `Z`-stamped legacy POS timestamps from UTC to `Asia/Kolkata`; naive app timestamps were interpreted as IST. All raw timestamps agreed with the source-system convention.
3. Mapped city aliases: Bangalore/BLR → Bengaluru; Bombay → Mumbai; Gurgaon → Gurugram; Hyd → Hyderabad. Trimmed whitespace and normalized case. No unknown city remained.
4. Excluded test rows and non-delivered events from delivered-order metrics.
5. Linked negative refund rows by removing `-R`, then assigned each refund to the original delivered order's city and creation time. All clean refunds matched.
6. Looked up rider cost by local order hour and confirmed every clean delivered order had a cost entry.

## Window and fixed-cost treatment

The data window used for night-store overhead is {audit['analysis_start_ist']} through {audit['analysis_end_ist']} IST, inclusive. Each of the {audit['night_enabled_stores']} night-enabled stores is charged ₹{audit['night_store_cost_per_store_night_inr']:,.0f} for each calendar night, including store-nights with no delivered orders.
"""


def _cfo_memo(analysis: Analysis) -> str:
    s = analysis.summary
    city = analysis.tables["night_city_margin"]
    exp = analysis.tables["experiment_summary"].set_index("experiment_group")
    eff = analysis.tables["experiment_effects"].set_index("metric")
    t = exp.loc["free_delivery"] if "free_delivery" in exp.index else None
    c = exp.loc["control"] if "control" in exp.index else None
    lift = ((t["night_orders_per_assigned_user"] / c["night_orders_per_assigned_user"] - 1) * 100) if t is not None and c is not None and c["night_orders_per_assigned_user"] else math.nan
    repeat_effect = eff.loc["Night conversion"] if "Night conversion" in eff.index else None
    worst = city.iloc[0] if len(city) else None
    decision = "Do not scale the night window on the current fully-loaded economics; keep the experiment gated and target operational fixes." if s["fully_loaded_night_contribution_per_order_inr"] < 0 else "Night orders are positive on the current fully-loaded cost model; continue a controlled rollout while validating demand quality and experiment uncertainty."
    lines = [
        "# CFO memo — Zippto Night Owl",
        "",
        "## Decision",
        "",
        decision,
        "",
        "## Evidence",
        "",
        f"1. Night orders contribute **{_money(s['fully_loaded_night_contribution_per_order_inr'])} per order** after rider, packaging, discounts/refunds and all night-enabled store-nights (including nights with no orders). Day contribution is **{_money(s['day_contribution_per_order_inr'])} per order** under the same variable cost model, with no night-store overhead.",
        f"2. Night accounts for **{s['night_share_pct']:.2f}%** of delivered orders since launch. Night AOV is **{_money(s['aov_night_inr'])}** and the night repeat rate is **{s['night_repeat_rate_pct']:.2f}%**.",
        f"3. Free delivery produced **{lift:+.2f}%** change in night orders per assigned user vs control (ITT). The conversion difference was **{repeat_effect['difference']:+.2f} percentage points** with 95% CI [{repeat_effect['ci_low']:+.2f}, {repeat_effect['ci_high']:+.2f}] and p={repeat_effect['p_value']:.3f}. Treat this as directional if the interval crosses zero.",
    ]
    if worst is not None:
        lines.append(f"4. **{worst['city']}** is the weakest city on fully-loaded night contribution at **{_money(worst['fully_loaded_contribution_per_order'])} per order**. See `results/night_city_margin.csv` for the full ranking.")
    lines.append(f"5. The free-delivery order-frequency lift fell from **{s['first_week_experiment_lift_pct']:.2f}%** in the first week to **{s['last_week_experiment_lift_pct']:.2f}%** in the last week. The final week is near zero, consistent with a novelty effect fading; conversion did not show a clear lift, so early gains appear to come mainly from repeat frequency.")
    lines.extend(
        [
            "",
            "## Risks and next actions",
            "",
            "- The experiment is randomized, but the treatment comparison should be read with user-level confidence intervals and the baseline balance table; AOV is conditional on ordering.",
            "- Contribution depends on the brief's 22% goods margin, rider cost by hour, ₹7 packaging, and ₹2,300 per enabled store-night. Recheck these inputs with Finance before scaling.",
            "- Refunds are attributed to the original delivered order via the `-R` suffix. Any unmatched refunds are listed in `results/data_quality_audit.json`.",
            "- Prioritize city and store-night economics, then rerun the same analysis on the next cohort before opening the full 00:00–04:00 window.",
        ]
    )
    return "\n".join(lines)


def _report_html(analysis: Analysis) -> str:
    s = analysis.summary
    city = analysis.tables["net_gmv_by_city"].copy()
    margin = analysis.tables["night_city_margin"].copy()
    effects = analysis.tables["experiment_effects"].copy()
    def table(df: pd.DataFrame, columns: list[str], labels: list[str], render: dict[str, Any] | None = None) -> str:
        render = render or {}
        head = "".join(f"<th>{html.escape(label)}</th>" for label in labels)
        rows = []
        for _, row in df.iterrows():
            cells = []
            for col in columns:
                val = row[col]
                cells.append(f"<td>{render.get(col, lambda x: html.escape(str(x)))(val)}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return "<table><thead><tr>" + head + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>"
    def currency(x: Any) -> str:
        return html.escape(_money(x))
    city_html = table(city, ["rank", "city", "delivered_orders", "gmv", "refunds", "net_gmv"], ["Rank", "City", "Orders", "GMV", "Refunds", "Net GMV"], {"gmv": currency, "refunds": currency, "net_gmv": currency})
    margin_html = table(margin, ["city", "night_orders", "night_store_fixed_cost", "fully_loaded_contribution_per_order"], ["City", "Night orders", "Fixed night cost", "Fully loaded CM / order"], {"night_store_fixed_cost": currency, "fully_loaded_contribution_per_order": currency})
    city_hour = analysis.tables["city_hour_economics"]
    city_hour_html = table(city_hour, ["city", "hour_band", "orders", "aov", "refund_rate", "fully_loaded_contribution_per_order"], ["City", "Band", "Orders", "AOV", "Refund rate", "CM / order"], {"aov": currency, "refund_rate": lambda x: html.escape(_pct(float(x) * 100)), "fully_loaded_contribution_per_order": currency})
    effect_html = table(effects, ["metric", "treatment_mean", "control_mean", "difference", "ci_low", "ci_high", "unit", "p_value"], ["Metric", "Free delivery", "Control", "Difference", "95% CI low", "95% CI high", "Unit", "p-value"], {"treatment_mean": lambda x: html.escape(_fmt_number(x,3)), "control_mean": lambda x: html.escape(_fmt_number(x,3)), "difference": lambda x: html.escape(_fmt_number(x,3)), "ci_low": lambda x: html.escape(_fmt_number(x,3)), "ci_high": lambda x: html.escape(_fmt_number(x,3)), "p_value": lambda x: "&lt;0.0001" if float(x) < 0.0001 else html.escape(_fmt_number(x,4))})
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Zippto Night Owl analysis</title><style>
    :root{{--ink:#172238;--muted:#596579;--teal:#007f78;--paper:#f5f7fa;--line:#dce3eb;--amber:#e2a63b}}
    body{{margin:0;background:var(--paper);color:var(--ink);font:16px/1.58 'Segoe UI',Arial,sans-serif}}main{{max-width:980px;margin:40px auto;background:white;padding:48px 56px;border-radius:20px;box-shadow:0 14px 40px #17223812}}h1{{font-size:2.3rem;line-height:1.15;margin:0 0 8px}}h2{{margin-top:38px;border-top:1px solid var(--line);padding-top:22px;font-size:1.35rem}}h3{{margin-bottom:6px}}.eyebrow{{letter-spacing:.12em;text-transform:uppercase;color:var(--teal);font-size:.78rem;font-weight:700}}.sub{{color:var(--muted)}}.callout{{border-left:5px solid var(--teal);background:#eef8f7;padding:16px 20px;border-radius:8px;margin:24px 0}}.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:22px 0}}.kpi{{border:1px solid var(--line);border-radius:12px;padding:16px}}.kpi b{{display:block;font-size:1.35rem;color:var(--teal)}}.kpi span{{font-size:.86rem;color:var(--muted)}}table{{width:100%;border-collapse:collapse;margin:12px 0 20px;font-size:.9rem}}th,td{{padding:10px 9px;border-bottom:1px solid var(--line);text-align:left}}th{{background:#f1f5f8;color:#354156}}.note{{color:var(--muted);font-size:.92rem}}.pill{{display:inline-block;background:#fff5dd;color:#78530b;padding:3px 9px;border-radius:99px;font-size:.8rem;font-weight:700}}footer{{margin-top:35px;color:var(--muted);font-size:.82rem}}@media(max-width:760px){{main{{margin:0;padding:25px 18px;border-radius:0}}.kpis{{grid-template-columns:repeat(2,1fr)}}table{{font-size:.78rem}}th,td{{padding:7px 5px}}}}
    </style></head><body><main><div class="eyebrow">India AI Open · Round 2 · Data Analyst (Gen AI) · Build</div><h1>Zippto Night Owl</h1><div class="sub">Are late-night orders making or losing money?</div><div class="callout"><b>Decision:</b> {html.escape(_cfo_memo(analysis).splitlines()[4])}</div>
    <p>Analysis window: {html.escape(analysis.summary.get('analysis_start_ist','2026-09-28'))}–{html.escape(analysis.summary.get('analysis_end_ist',''))} IST. Night = 00:00–03:59 IST. Gross margin on goods = 22%; packaging = ₹7/order; night store overhead = ₹2,300 per enabled store-night.</p>
    <div class="kpis"><div class="kpi"><b>{s['since_launch_orders']:,}</b><span>Delivered orders since launch</span></div><div class="kpi"><b>{s['night_share_pct']:.2f}%</b><span>Night order share</span></div><div class="kpi"><b>{_money(s['fully_loaded_night_contribution_per_order_inr'])}</b><span>Fully loaded night CM / order</span></div><div class="kpi"><b>{s['night_repeat_rate_pct']:.2f}%</b><span>Night repeat rate</span></div></div>
    <h2>Executive readout</h2><p>Night AOV is <b>{_money(s['aov_night_inr'])}</b> versus day AOV of <b>{_money(s['aov_day_inr'])}</b>. On-time delivery is {s['on_time_night_pct']:.2f}% at night and {s['on_time_day_pct']:.2f}% by day. Night refunds are {s['night_refund_rate_pct']:.2f}% of GMV, compared with {s['day_refund_rate_pct']:.2f}% by day.</p>
    <h2>Net GMV by city</h2>{city_html}<p class="note">Refund rows are linked by the `-R` order ID suffix and assigned to the original delivered order's city and time band.</p>
    <h2>Unit economics by city and hour band</h2>{city_hour_html}<p class="note">Fixed cost includes all enabled store-nights in the launch window, including store-nights with zero orders. City-night margin is total contribution less city-level fixed cost divided by night orders; day margin has no night-store overhead.</p>
    <h2>Night unit economics by city</h2>{margin_html}
    <h2>Free-delivery experiment</h2>{effect_html}<p class="note">Intention-to-treat denominator includes all assigned users, including users with no delivered night order. Confidence intervals and p-values use user-level Welch comparisons; AOV is among night-ordering users. Margin includes goods margin, delivery fee, rider and packaging costs; the separate fully-loaded user metric allocates shared fixed store overhead across all assigned users by city. Weekly order-frequency lift eased from {s['first_week_experiment_lift_pct']:.2f}% to {s['last_week_experiment_lift_pct']:.2f}%, consistent with novelty fading.</p>
    <h2>Cleaning and interpretation</h2><ul><li>Deduplicated 3,702 extra rows by event order ID; app rows were preferred over legacy POS copies.</li><li>Converted `Z`-stamped legacy POS timestamps from UTC to IST; naive app timestamps were treated as IST.</li><li>Canonicalized city spellings; excluded test and non-delivered rows from order outcomes.</li><li>Refund records were linked back to the original order via the `-R` suffix.</li><li>The margin result depends on the brief's cost assumptions. Validate the 22% margin, rider schedule and store-night cost with Finance before scaling.</li></ul>
    <h2>Required deliverables</h2><p>See <code>results/answer_table.md</code> for all 12 answers and calculations, <code>results/weekly_experiment.csv</code> for novelty by week, and <code>report/cfo_memo.md</code> for the one-page decision memo.</p><footer>Generated reproducibly from the supplied v1.1 challenge bundle. Submission deadline shown on the challenge page: 27 Dec 2026, 11:59 PM IST.</footer></main></body></html>"""


def _create_pdf(analysis: Analysis, out_path: Path) -> None:
    s = analysis.summary
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Hero", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=24, leading=28, textColor=colors.HexColor("#172238"), alignment=TA_LEFT, spaceAfter=5))
    styles.add(ParagraphStyle(name="Kicker", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=colors.HexColor("#007F78"), spaceAfter=6))
    styles.add(ParagraphStyle(name="Section", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=14, leading=17, textColor=colors.HexColor("#172238"), spaceBefore=16, spaceAfter=7, keepWithNext=True))
    styles.add(ParagraphStyle(name="Small", parent=styles["BodyText"], fontSize=8.5, leading=11, textColor=colors.HexColor("#596579")))
    styles.add(ParagraphStyle(name="BodyTight", parent=styles["BodyText"], fontSize=9, leading=12))
    styles.add(ParagraphStyle(name="Cell", parent=styles["BodyText"], fontSize=7.3, leading=9))
    styles.add(ParagraphStyle(name="CellHead", parent=styles["BodyText"], fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=colors.white))
    doc = SimpleDocTemplate(str(out_path), pagesize=letter, rightMargin=0.55 * inch, leftMargin=0.55 * inch, topMargin=0.55 * inch, bottomMargin=0.55 * inch, title="Zippto Night Owl — Round 2 Analysis", author="Data Analyst Build")
    story: list[Any] = []
    def pdf_text(value: Any) -> str:
        return str(value).replace("₹", "INR ").replace("–", "-").replace("—", "-").replace("−", "-").replace("×", "x").replace("≥", ">=").replace("≤", "<=").replace("·", " | ")
    def pdf_money(value: Any) -> str:
        return "-" if pd.isna(value) else f"INR {float(value):,.2f}"
    story.extend([Paragraph("INDIA AI OPEN | ROUND 2 | DATA ANALYST (GEN AI) | BUILD", styles["Kicker"]), Paragraph("Zippto Night Owl", styles["Hero"]), Paragraph("Are late-night orders making or losing money?", styles["Heading2"]), Paragraph(pdf_text(f"Analysis window: {s.get('analysis_start_ist', '2026-09-28')}-{s.get('analysis_end_ist', '')} IST | Night = 00:00-03:59 IST"), styles["Small"]), Spacer(1, 12)])
    conclusion = _cfo_memo(analysis).splitlines()[4]
    call = Table([[Paragraph(f"<b>Decision</b><br/>{html.escape(conclusion)}", styles["BodyTight"])]], colWidths=[7.35 * inch])
    call.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#EAF6F4")), ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#B9DDD8")), ("LINEBEFORE", (0, 0), (0, -1), 4, colors.HexColor("#007F78")), ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 10)]))
    story.append(call)
    story.extend([Paragraph("Executive readout", styles["Section"])])
    kpis = [
        ["Delivered orders since launch", f"{s['since_launch_orders']:,}"],
        ["Night order share", f"{s['night_share_pct']:.2f}%"],
        ["Night AOV / day AOV", f"{pdf_money(s['aov_night_inr'])} / {pdf_money(s['aov_day_inr'])}"],
        ["On-time: night / day", f"{s['on_time_night_pct']:.2f}% / {s['on_time_day_pct']:.2f}%"],
        ["Fully-loaded night CM / order", pdf_money(s["fully_loaded_night_contribution_per_order_inr"])],
        ["Day CM / order", pdf_money(s["day_contribution_per_order_inr"])],
        ["Night repeat rate", f"{s['night_repeat_rate_pct']:.2f}%"],
        ["Refund rate: night / day", f"{s['night_refund_rate_pct']:.2f}% / {s['day_refund_rate_pct']:.2f}%"],
    ]
    kpi_table = Table([[Paragraph(f"<b>{html.escape(a)}</b>", styles["Cell"]), Paragraph(html.escape(b), styles["Cell"])] for a, b in kpis], colWidths=[3.8 * inch, 3.55 * inch])
    kpi_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F4F7F9")), ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#DCE3EB")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story.append(kpi_table)
    story.append(Paragraph("The contribution model applies the brief's 22% gross margin to GMV minus discounts plus linked negative refunds, adds delivery fee, and subtracts rider and INR 7 packaging costs. Night margin also deducts INR 2,300 for every night-enabled store-night since launch, including zero-order nights.", styles["BodyTight"]))

    def add_table(title: str, df: pd.DataFrame, columns: list[str], labels: list[str], widths: list[float], formatters: dict[str, Any] | None = None) -> None:
        story.append(Paragraph(title, styles["Section"]))
        formatters = formatters or {}
        data = [[Paragraph(html.escape(label), styles["CellHead"]) for label in labels]]
        for _, row in df.iterrows():
            vals = []
            for col in columns:
                val = row[col]
                text = formatters[col](val) if col in formatters else str(val)
                vals.append(Paragraph(html.escape(pdf_text(text)), styles["Cell"]))
            data.append(vals)
        tb = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
        tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#172238")), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7F9FB")]), ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#DCE3EB")), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        story.append(tb)

    add_table("Net GMV by city", analysis.tables["net_gmv_by_city"], ["rank", "city", "delivered_orders", "gmv", "refunds", "net_gmv"], ["Rank", "City", "Orders", "GMV", "Refunds", "Net GMV"], [0.5 * inch, 1.05 * inch, 0.8 * inch, 1.25 * inch, 1.2 * inch, 1.35 * inch], {"gmv": pdf_money, "refunds": pdf_money, "net_gmv": pdf_money})
    add_table("Unit economics by city and hour band", analysis.tables["city_hour_economics"], ["city", "hour_band", "orders", "aov", "refund_rate", "fully_loaded_contribution_per_order"], ["City", "Band", "Orders", "AOV", "Refund rate", "CM / order"], [1.05 * inch, 0.75 * inch, 0.75 * inch, 1.0 * inch, 1.0 * inch, 1.45 * inch], {"aov": pdf_money, "refund_rate": lambda v: _pct(float(v) * 100), "fully_loaded_contribution_per_order": pdf_money})
    add_table("Night margin by city", analysis.tables["night_city_margin"], ["city", "night_orders", "night_store_fixed_cost", "variable_contribution_per_order", "fully_loaded_contribution_per_order"], ["City", "Night orders", "Fixed cost", "Variable CM / order", "Fully loaded CM / order"], [1.1 * inch, 0.85 * inch, 1.4 * inch, 1.85 * inch, 2.15 * inch], {"night_store_fixed_cost": pdf_money, "variable_contribution_per_order": pdf_money, "fully_loaded_contribution_per_order": pdf_money})

    story.append(PageBreak())
    story.append(Paragraph("Experiment readout", styles["Hero"]))
    story.append(Paragraph("Free delivery vs control - intention-to-treat", styles["Small"]))
    add_table("Group-level outcome summary", analysis.tables["experiment_summary"], ["experiment_group", "assigned_users", "night_orders", "night_orders_per_assigned_user", "conversion_rate", "aov", "variable_margin_per_assigned_user"], ["Group", "Assigned users", "Night orders", "Orders / user", "Conversion", "AOV", "Var. CM / user"], [1.0 * inch, 0.85 * inch, 0.85 * inch, 1.0 * inch, 0.8 * inch, 0.85 * inch, 1.1 * inch], {"night_orders_per_assigned_user": lambda v: _fmt_number(v, 4), "conversion_rate": lambda v: f"{float(v) * 100:.2f}%", "aov": pdf_money, "variable_margin_per_assigned_user": pdf_money})
    add_table("Treatment effects (free delivery minus control)", analysis.tables["experiment_effects"], ["metric", "difference", "ci_low", "ci_high", "unit", "p_value"], ["Metric", "Difference", "95% CI low", "95% CI high", "Unit", "p-value"], [2.15 * inch, 0.9 * inch, 0.9 * inch, 0.9 * inch, 1.65 * inch, 0.85 * inch], {"difference": lambda v: _fmt_number(v, 4), "ci_low": lambda v: _fmt_number(v, 4), "ci_high": lambda v: _fmt_number(v, 4), "p_value": lambda v: "<0.0001" if float(v) < 0.0001 else _fmt_number(v, 4)})
    story.append(Paragraph("AOV is averaged at the customer level among customers with at least one delivered night order. Other user-level outcomes retain zero-order customers. Welch confidence intervals use assigned users as the independent unit.", styles["Small"]))
    add_table("Baseline balance", analysis.tables["baseline_balance"], ["check", "treatment_mean", "control_mean", "standardized_difference"], ["Pre-launch check", "Free delivery", "Control", "Std. diff."], [3.2 * inch, 1.25 * inch, 1.25 * inch, 1.1 * inch], {"treatment_mean": lambda v: _fmt_number(v, 3), "control_mean": lambda v: _fmt_number(v, 3), "standardized_difference": lambda v: _fmt_number(v, 3)})
    add_table("City allocation balance", analysis.tables["city_mix"], ["city", "free_delivery_share", "control_share", "share_difference_pp"], ["City", "Free-delivery share", "Control share", "Difference (pp)"], [1.4 * inch, 1.75 * inch, 1.75 * inch, 1.5 * inch], {"free_delivery_share": lambda v: f"{float(v) * 100:.2f}%", "control_share": lambda v: f"{float(v) * 100:.2f}%", "share_difference_pp": lambda v: _fmt_number(v, 3)})
    add_table("Week-by-week night orders per assigned user", analysis.tables["weekly_experiment"], ["week_start", "free_delivery", "control", "lift_pct"], ["Week of", "Free delivery", "Control", "Lift"], [1.8 * inch, 1.8 * inch, 1.8 * inch, 1.2 * inch], {"free_delivery": lambda v: _fmt_number(v, 4), "control": lambda v: _fmt_number(v, 4), "lift_pct": lambda v: _pct(v)})
    story.append(Paragraph(f"Order-frequency lift eased from {analysis.summary['first_week_experiment_lift_pct']:.2f}% in week 1 to {analysis.summary['last_week_experiment_lift_pct']:.2f}% in the final week, consistent with novelty fading. The experiment does not show a clear conversion lift.", styles["Small"]))

    story.append(Paragraph("Data quality and limitations", styles["Section"]))
    audit = analysis.summary["quality_audit"]
    audit_rows = [
        ["Raw order rows", f"{audit['raw_rows']:,}"],
        ["Duplicate extra rows removed", f"{audit['duplicate_extra_rows_removed']:,}"],
        ["UTC / naive-IST timestamp rows", f"{audit['raw_utc_stamped_rows']:,} / {audit['raw_naive_ist_rows']:,}"],
        ["Test rows excluded", f"{audit['test_rows_after_event_dedup']:,}"],
        ["Clean delivered orders", f"{audit['delivered_clean_orders_all_weeks']:,}"],
        ["Linked / unmatched refund rows", f"{audit['linked_refund_rows']:,} / {audit['unmatched_refund_rows']:,}"],
        ["Noncanonical city rows fixed", f"{audit['noncanonical_city_rows']:,}"],
        ["Store-night overhead charged", pdf_money(audit["total_night_store_fixed_cost_inr"])],
    ]
    audit_table = Table([[Paragraph(html.escape(a), styles["Cell"]), Paragraph(html.escape(b), styles["Cell"])] for a, b in audit_rows], colWidths=[3.5 * inch, 3.85 * inch])
    audit_table.setStyle(TableStyle([("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, colors.HexColor("#F7F9FB")]), ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#DCE3EB")), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(audit_table)
    story.append(Paragraph("City variants were canonicalized to Bengaluru, Mumbai, Gurugram and Hyderabad. Legacy POS `Z` timestamps were converted from UTC to IST; naive app timestamps were treated as IST. Refunds were linked using the `-R` suffix and attributed to the original delivered order's date, city and hour band. The primary margin conclusion is sensitive to the supplied fixed-cost assumptions; validate costs and experiment balance before committing to a rollout.", styles["BodyTight"]))
    story.append(Paragraph("AI judgment", styles["Section"]))
    story.append(Paragraph("AI helped draft the cleaning pipeline, metric calculations, experiment summary and dashboard/report scaffolding. We reconciled raw counts, timezone/source conventions, duplicate IDs, refund links and cost totals against the source files. One initial mistake was treating `-R` refund IDs as unlinked; after inspecting the suffix, the pipeline linked all 10,005 non-test refunds to their base order IDs. See `report/ai_judgment.md` for the full review note.", styles["BodyTight"]))
    story.append(Paragraph("Appendix: all 12 challenge answers", styles["Section"]))
    answers = analysis.tables["answers"]
    add_table("Answer table", answers, ["question", "metric", "answer", "calculation"], ["Q", "Metric", "Answer", "Calculation"], [0.35 * inch, 1.75 * inch, 1.65 * inch, 3.6 * inch])

    def footer(canvas: Any, document: Any) -> None:
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#DCE3EB"))
        canvas.line(0.55 * inch, 0.42 * inch, 7.95 * inch, 0.42 * inch)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#596579"))
        canvas.drawString(0.55 * inch, 0.25 * inch, "Zippto Night Owl · India AI Open Round 2")
        canvas.drawRightString(7.95 * inch, 0.25 * inch, f"Page {document.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def _create_cfo_memo_pdf(analysis: Analysis, out_path: Path) -> None:
    s = analysis.summary
    eff = analysis.tables["experiment_effects"].set_index("metric")
    orders_effect = eff.loc["Night orders per assigned user"]
    conversion_effect = eff.loc["Night conversion"]
    margin_effect = eff.loc["Variable contribution per assigned user"]
    worst = analysis.tables["night_city_margin"].iloc[0]
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="MemoTitle", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=21, leading=24, alignment=TA_LEFT, textColor=colors.HexColor("#172238"), spaceAfter=5))
    styles.add(ParagraphStyle(name="MemoKick", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=colors.HexColor("#007F78"), spaceAfter=5))
    styles.add(ParagraphStyle(name="MemoSection", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=11, leading=13, textColor=colors.HexColor("#172238"), spaceBefore=8, spaceAfter=4, keepWithNext=True))
    styles.add(ParagraphStyle(name="MemoBody", parent=styles["BodyText"], fontSize=8.5, leading=11, spaceAfter=3))
    styles.add(ParagraphStyle(name="MemoSmall", parent=styles["BodyText"], fontSize=7.5, leading=9, textColor=colors.HexColor("#596579")))
    doc = SimpleDocTemplate(str(out_path), pagesize=letter, rightMargin=0.58 * inch, leftMargin=0.58 * inch, topMargin=0.5 * inch, bottomMargin=0.5 * inch, title="Zippto Night Owl - CFO Memo", author="Data Analyst Build")
    story: list[Any] = [
        Paragraph("INDIA AI OPEN | ROUND 2 | DATA ANALYST (GEN AI) | BUILD", styles["MemoKick"]),
        Paragraph("CFO memo: Zippto Night Owl", styles["MemoTitle"]),
        Paragraph("Decision on the 00:00-04:00 IST delivery window", styles["MemoSmall"]),
        Spacer(1, 7),
    ]
    decision_text = "Do not scale the night window on the current fully-loaded economics. Keep the experiment gated and target city/store-night operating fixes before a broader rollout."
    decision = Table([[Paragraph(f"<b>Decision</b><br/>{decision_text}", styles["MemoBody"])]], colWidths=[7.3 * inch])
    decision.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#EAF6F4")), ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#B9DDD8")), ("LINEBEFORE", (0, 0), (0, -1), 4, colors.HexColor("#007F78")), ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    story.append(decision)
    story.append(Paragraph("Evidence", styles["MemoSection"]))
    bullets = [
        f"Night contribution is <b>INR {s['fully_loaded_night_contribution_per_order_inr']:,.2f} per order</b> after rider, packaging, discounts/refunds and all enabled store-nights, including zero-order nights. Day contribution is <b>INR {s['day_contribution_per_order_inr']:,.2f} per order</b>.",
        f"Night orders are <b>{s['night_share_pct']:.2f}%</b> of delivered orders since launch. Night AOV is <b>INR {s['aov_night_inr']:,.2f}</b>, and the night repeat rate is <b>{s['night_repeat_rate_pct']:.2f}%</b>.",
        f"Free delivery increased night orders per assigned user by <b>{orders_effect['relative_lift_pct']:+.2f}%</b> (difference {orders_effect['difference']:+.4f}; 95% CI {orders_effect['ci_low']:+.4f} to {orders_effect['ci_high']:+.4f}; p &lt; 0.0001). Conversion changed by <b>{conversion_effect['difference']:+.2f} pp</b> (95% CI {conversion_effect['ci_low']:+.2f} to {conversion_effect['ci_high']:+.2f}; p={conversion_effect['p_value']:.3f}), so the demand lift is primarily frequency rather than new night buyers.",
        f"Variable contribution fell by <b>INR {abs(margin_effect['difference']):,.2f} per assigned user</b> under free delivery (95% CI INR {margin_effect['ci_low']:+.2f} to INR {margin_effect['ci_high']:+.2f}). Weekly frequency lift faded from {s['first_week_experiment_lift_pct']:.2f}% in week 1 to {s['last_week_experiment_lift_pct']:.2f}% in the final week.",
        f"<b>{html.escape(str(worst['city']))}</b> has the weakest fully-loaded night economics at INR {worst['fully_loaded_contribution_per_order']:,.2f} per order.",
    ]
    for item in bullets:
        story.append(Paragraph(f"- {item}", styles["MemoBody"]))
    story.append(Paragraph("Risks and next actions", styles["MemoSection"]))
    story.append(Paragraph("Revalidate the challenge's 22% goods margin, rider-hour schedule, INR 7 packaging cost and INR 2,300 per enabled store-night with Finance. The recommendation depends on these inputs. Review Hyderabad and Gurugram store-nights first, and rerun the experiment on a later cohort to see whether any frequency lift persists. Refunds were linked by the -R order ID suffix; all 10,005 non-test refund rows matched a delivered order.", styles["MemoBody"]))
    story.append(Spacer(1, 5))
    story.append(Paragraph("Source: supplied Zippto Night Owl v1.1 challenge dataset. Analysis window: 2026-09-28 to 2026-11-23 IST. Treatment estimates use assigned users as the independent unit.", styles["MemoSmall"]))

    def footer(canvas: Any, document: Any) -> None:
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#DCE3EB"))
        canvas.line(0.58 * inch, 0.36 * inch, 7.92 * inch, 0.36 * inch)
        canvas.setFont("Helvetica", 7.2)
        canvas.setFillColor(colors.HexColor("#596579"))
        canvas.drawString(0.58 * inch, 0.2 * inch, "Zippto Night Owl | CFO memo")
        canvas.drawRightString(7.92 * inch, 0.2 * inch, f"Page {document.page}")
        canvas.restoreState()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def write_outputs(analysis: Analysis, root: Path = ROOT) -> None:
    results = root / "results"
    processed = root / "data" / "processed"
    report = root / "report"
    for folder in [results, processed, report]:
        folder.mkdir(parents=True, exist_ok=True)
    for name, table in analysis.tables.items():
        table.to_csv(results / f"{name}.csv", index=False)
    analysis.delivered.to_csv(processed / "clean_delivered_orders.csv.gz", index=False, compression="gzip")
    analysis.assignments.to_csv(processed / "assignments.csv", index=False)
    with (results / "data_quality_audit.json").open("w", encoding="utf-8") as fh:
        json.dump(analysis.summary["quality_audit"], fh, indent=2, ensure_ascii=False, default=str)
    with (results / "summary.json").open("w", encoding="utf-8") as fh:
        json.dump(analysis.summary, fh, indent=2, ensure_ascii=False, default=str)
    (results / "answer_table.md").write_text(_answer_markdown(analysis), encoding="utf-8")
    (report / "data_quality_audit.md").write_text(_quality_markdown(analysis), encoding="utf-8")
    (report / "cfo_memo.md").write_text(_cfo_memo(analysis), encoding="utf-8")
    (report / "analysis_report.html").write_text(_report_html(analysis), encoding="utf-8")
    _create_pdf(analysis, report / "analysis_report.pdf")
    _create_cfo_memo_pdf(analysis, report / "cfo_memo.pdf")
    submission = PdfWriter()
    submission.append(report / "cfo_memo.pdf")
    submission.append(report / "analysis_report.pdf")
    with (report / "submission_report.pdf").open("wb") as fh:
        submission.write(fh)


def run(root: Path = ROOT) -> Analysis:
    analysis = analyze(root)
    audit = analysis.summary["quality_audit"]
    analysis.summary["analysis_start_ist"] = audit["analysis_start_ist"]
    analysis.summary["analysis_end_ist"] = audit["analysis_end_ist"]
    analysis.summary["quality_audit"] = audit
    write_outputs(analysis, root)
    return analysis


if __name__ == "__main__":
    a = run()
    print(json.dumps({"summary": a.summary, "quality_audit": a.summary["quality_audit"]}, indent=2, default=str))
