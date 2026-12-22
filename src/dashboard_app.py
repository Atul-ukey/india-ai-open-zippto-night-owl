from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "processed" / "clean_delivered_orders.csv.gz"
DATA_PARTS_DIR = ROOT / "data" / "processed" / "dashboard_parts"
ASSIGNMENTS_PATH = ROOT / "data" / "processed" / "assignments.csv"
CITY_MARGIN_PATH = ROOT / "results" / "night_city_margin.csv"
AUDIT_PATH = ROOT / "results" / "data_quality_audit.json"
WEEKLY_EXP_PATH = ROOT / "results" / "weekly_experiment.csv"
COLORS = {"Night": "#007F78", "Day": "#B07A20", "free_delivery": "#007F78", "control": "#7B8798"}


st.set_page_config(page_title="Zippto Night Owl | India AI Open", page_icon="🌙", layout="wide")
st.markdown(
    """
    <style>
    .block-container {padding-top: 1.5rem; max-width: 1500px;}
    [data-testid="stMetric"] {background:#f5f8fa;border:1px solid #dce3eb;padding:15px 18px;border-radius:13px;}
    [data-testid="stMetricLabel"] {color:#596579;}
    h1,h2,h3 {color:#172238;}
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(show_spinner="Loading cleaned challenge data…")
def load_data() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    data_parts = sorted(DATA_PARTS_DIR.glob("orders_part_*.csv.gz"))
    if data_parts:
        orders = pd.concat(
            [pd.read_csv(path, compression="gzip") for path in data_parts],
            ignore_index=True,
        )
    else:
        orders = pd.read_csv(DATA_PATH, compression="gzip")
    assignments = pd.read_csv(ASSIGNMENTS_PATH)
    city_margin = pd.read_csv(CITY_MARGIN_PATH)
    with AUDIT_PATH.open("r", encoding="utf-8") as fh:
        audit = json.load(fh)
    with WEEKLY_EXP_PATH.open("r", encoding="utf-8") as fh:
        weekly = pd.read_csv(fh)
    orders["since_launch"] = orders["since_launch"].astype(str).str.lower().eq("true")
    orders["hour"] = pd.to_numeric(orders["hour"], errors="coerce").fillna(-1).astype(int)
    orders["date_ist"] = pd.to_datetime(orders["date_ist"], errors="coerce")
    orders["gmv"] = pd.to_numeric(orders["gmv"], errors="coerce").fillna(0.0)
    orders["net_gmv"] = pd.to_numeric(orders["net_gmv"], errors="coerce").fillna(0.0)
    orders["refund_amount"] = pd.to_numeric(orders["refund_amount"], errors="coerce").fillna(0.0)
    orders["variable_contribution"] = pd.to_numeric(orders["variable_contribution"], errors="coerce").fillna(0.0)
    orders["delivered_minutes"] = pd.to_numeric(orders["delivered_minutes"], errors="coerce")
    orders["promised_minutes"] = pd.to_numeric(orders["promised_minutes"], errors="coerce")
    return orders, assignments, city_margin, {"audit": audit, "weekly": weekly}


orders, assignments, city_margin, metadata = load_data()
audit = metadata["audit"]
weekly = metadata["weekly"]

st.title("Zippto Night Owl")
st.caption("Round 2 · Data Analyst (Gen AI) · Build · Night = 00:00–03:59 IST")
st.markdown("Use the filters to inspect demand, service, refunds and contribution by city, hour band, week and experiment arm.")

with st.sidebar:
    st.header("Explore the data")
    include_prelaunch = st.checkbox("Include pre-launch weeks", value=False)
    base = orders.copy() if include_prelaunch else orders.loc[orders["since_launch"]].copy()
    cities = sorted(base["city"].dropna().unique().tolist())
    selected_cities = st.multiselect("City", cities, default=cities)
    hour_band = st.selectbox("Hour band", ["All", "Night", "Day"])
    weeks = sorted(base["week_start"].dropna().unique().tolist())
    selected_week = st.selectbox("Week", ["All weeks"] + weeks)
    groups = [g for g in ["free_delivery", "control", "Unassigned"] if g in set(base["experiment_group"].astype(str))]
    selected_group = st.selectbox("Experiment group", ["All groups"] + groups)

scope = base.loc[base["city"].isin(selected_cities)].copy()
if selected_week != "All weeks":
    scope = scope.loc[scope["week_start"].eq(selected_week)]
scope_all_hours = scope.copy()
if selected_group != "All groups":
    scope_all_hours = scope_all_hours.loc[scope_all_hours["experiment_group"].astype(str).eq(selected_group)]
if hour_band != "All":
    scope = scope.loc[scope["hour_band"].eq(hour_band)]
if selected_group != "All groups":
    scope = scope.loc[scope["experiment_group"].astype(str).eq(selected_group)]


def selected_fixed_cost() -> float:
    if hour_band == "Day" or not selected_cities:
        return 0.0
    window_start = pd.Timestamp(audit["analysis_start_ist"])
    window_end = pd.Timestamp(audit["analysis_end_ist"])
    if selected_week != "All weeks":
        week_start = pd.Timestamp(selected_week)
        week_end = week_start + pd.Timedelta(days=6)
        start = max(window_start, week_start)
        end = min(window_end, week_end)
        n_days = max(0, (end - start).days + 1)
    else:
        n_days = int(audit["nights_in_store_cost_window"])
    if n_days == 0:
        return 0.0
    days_total = max(int(audit["nights_in_store_cost_window"]), 1)
    by_city = city_margin.set_index("city")["night_store_fixed_cost"].to_dict()
    group_counts = assignments.groupby(["city", "experiment_group"]).size()
    city_counts = assignments.groupby("city").size()
    cost = 0.0
    for city in selected_cities:
        city_cost = float(by_city.get(city, 0.0)) / days_total * n_days
        if selected_group in ("free_delivery", "control"):
            share = float(group_counts.get((city, selected_group), 0)) / max(int(city_counts.get(city, 0)), 1)
            city_cost *= share
        elif selected_group == "Unassigned":
            city_cost = 0.0
        cost += city_cost
    return cost


fixed_cost = selected_fixed_cost()
order_count = int(scope["order_id"].nunique())
gmv = float(scope["gmv"].sum())
net_gmv = float(scope["net_gmv"].sum())
aov = gmv / order_count if order_count else 0.0
on_time = float((scope["delivered_minutes"] <= scope["promised_minutes"]).mean()) if order_count else 0.0
contribution_total = float(scope["variable_contribution"].sum() - fixed_cost)
contribution_per_order = contribution_total / order_count if order_count else 0.0
night_scope = scope_all_hours.loc[scope_all_hours["hour_band"].eq("Night")]
night_customer_orders = night_scope.groupby("customer_id")["order_id"].nunique()
night_repeat = float((night_customer_orders >= 2).mean()) if len(night_customer_orders) else 0.0

k1, k2, k3, k4, k5, k6 = st.columns(6)
k1.metric("Delivered orders", f"{order_count:,}")
k2.metric("GMV", f"₹{gmv:,.0f}")
k3.metric("Net GMV", f"₹{net_gmv:,.0f}")
k4.metric("AOV", f"₹{aov:,.2f}")
k5.metric("On-time", f"{on_time:.1%}")
k6.metric("Night repeat rate", f"{night_repeat:.1%}")
st.metric(
    "Contribution per selected order",
    f"₹{contribution_per_order:,.2f}" if order_count else "—",
    help=f"Variable contribution less ₹{fixed_cost:,.0f} selected shared night-store overhead. Fixed cost is allocated across experiment arms by each city's assigned-user share.",
)

left, right = st.columns([1.2, 1])
with left:
    st.subheader("Order and GMV trend")
    daily = (
        scope.groupby(["date_ist", "hour_band"], as_index=False)
        .agg(orders=("order_id", "nunique"), net_gmv=("net_gmv", "sum"))
    )
    if len(daily):
        fig = px.line(daily, x="date_ist", y="orders", color="hour_band", markers=False, color_discrete_map=COLORS)
        fig.update_layout(height=330, margin=dict(l=10, r=10, t=10, b=10), legend_title_text="Hour band", xaxis_title="IST date", yaxis_title="Delivered orders")
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No orders match the selected filters.")

with right:
    st.subheader("Contribution by city and hour band")
    city_hour = (
        scope.groupby(["city", "hour_band"], as_index=False)
        .agg(orders=("order_id", "nunique"), variable_contribution=("variable_contribution", "sum"))
    )
    if len(city_hour):
        city_hour["selected_fixed_cost"] = 0.0
        if hour_band != "Day":
            for city in selected_cities:
                if selected_week == "All weeks":
                    days = int(audit["nights_in_store_cost_window"])
                else:
                    wk = pd.Timestamp(selected_week)
                    start = max(wk, pd.Timestamp(audit["analysis_start_ist"]))
                    end = min(wk + pd.Timedelta(days=6), pd.Timestamp(audit["analysis_end_ist"]))
                    days = max(0, (end - start).days + 1)
                cost = float(city_margin.loc[city_margin["city"].eq(city), "night_store_fixed_cost"].sum())
                cost = cost / max(int(audit["nights_in_store_cost_window"]), 1) * days
                if selected_group in ("free_delivery", "control"):
                    city_counts = assignments.groupby("city").size()
                    group_counts = assignments.groupby(["city", "experiment_group"]).size()
                    cost *= float(group_counts.get((city, selected_group), 0)) / max(int(city_counts.get(city, 0)), 1)
                city_hour.loc[city_hour["city"].eq(city) & city_hour["hour_band"].eq("Night"), "selected_fixed_cost"] = cost
        city_hour["fully_loaded_cm_per_order"] = (city_hour["variable_contribution"] - city_hour["selected_fixed_cost"]) / city_hour["orders"]
        st.dataframe(
            city_hour[["city", "hour_band", "orders", "fully_loaded_cm_per_order"]].rename(
                columns={"city": "City", "hour_band": "Band", "orders": "Orders", "fully_loaded_cm_per_order": "CM / order (₹)"}
            ),
            hide_index=True,
            use_container_width=True,
        )

st.subheader("Experiment frequency and novelty")
if selected_week == "All weeks" and selected_group == "All groups" and not include_prelaunch and selected_cities == cities and hour_band == "All":
    fig = go.Figure()
    for group, color in [("free_delivery", COLORS["free_delivery"]), ("control", COLORS["control"])]:
        if group in weekly.columns:
            fig.add_trace(go.Scatter(x=weekly["week_start"], y=weekly[group], name=group.replace("_", " ").title(), mode="lines+markers", line=dict(color=color, width=3)))
    fig.update_layout(height=310, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="Week starting (IST)", yaxis_title="Night orders / assigned user", legend_title_text="Group")
    st.plotly_chart(fig, use_container_width=True)
    if len(weekly):
        st.caption(f"Free-delivery frequency lift eased from {weekly.iloc[0]['lift_pct']:.1f}% in week 1 to {weekly.iloc[-1]['lift_pct']:.1f}% in the final week. The conversion difference is not statistically clear in the user-level readout.")
else:
    selected_assignments = assignments.loc[assignments["city"].isin(selected_cities)].copy()
    if selected_group != "All groups":
        selected_assignments = selected_assignments.loc[selected_assignments["experiment_group"].eq(selected_group)]
    night_counts = (
        scope_all_hours.loc[scope_all_hours["hour_band"].eq("Night")]
        .groupby("customer_id").size().rename("night_orders").reset_index()
    )
    selected_assignments = selected_assignments.merge(night_counts, on="customer_id", how="left")
    selected_assignments["night_orders"] = selected_assignments["night_orders"].fillna(0)
    by_group = (
        selected_assignments.groupby("experiment_group", as_index=False)
        .agg(assigned_users=("customer_id", "nunique"), night_orders=("night_orders", "sum"), night_buyers=("night_orders", lambda x: int((x > 0).sum())))
    )
    by_group["night_orders_per_assigned_user"] = by_group["night_orders"] / by_group["assigned_users"]
    by_group["night_conversion"] = by_group["night_buyers"] / by_group["assigned_users"]
    st.dataframe(by_group, hide_index=True, use_container_width=True)
    st.caption("Experiment outcomes remain night-order outcomes; city, week and group filters apply, and the denominator keeps all assigned users in the selected scope.")

st.subheader("Filtered drill-down")
drill = (
    scope.groupby(["city", "hour_band", "week_start"], as_index=False)
    .agg(
        orders=("order_id", "nunique"),
        customers=("customer_id", "nunique"),
        gmv=("gmv", "sum"),
        refund_amount=("refund_amount", "sum"),
        net_gmv=("net_gmv", "sum"),
        aov=("gmv", "mean"),
        on_time_rate=("delivered_minutes", lambda x: (x <= scope.loc[x.index, "promised_minutes"]).mean()),
        variable_contribution=("variable_contribution", "sum"),
    )
)
if len(drill):
    drill["refund_rate"] = drill["refund_amount"] / drill["gmv"].replace(0, pd.NA)
    st.dataframe(
        drill.rename(columns={
            "city": "City", "hour_band": "Band", "week_start": "Week", "orders": "Orders", "customers": "Customers",
            "gmv": "GMV (₹)", "refund_amount": "Refunds (₹)", "net_gmv": "Net GMV (₹)", "aov": "AOV (₹)",
            "on_time_rate": "On-time %", "variable_contribution": "Variable contribution (₹)", "refund_rate": "Refund rate",
        }).style.format({"GMV (₹)": "{:,.2f}", "Refunds (₹)": "{:,.2f}", "Net GMV (₹)": "{:,.2f}", "AOV (₹)": "{:,.2f}", "On-time %": "{:.1%}", "Variable contribution (₹)": "{:,.2f}", "Refund rate": "{:.1%}"}),
        hide_index=True,
        use_container_width=True,
    )
else:
    st.info("No rows match these filters.")

with st.expander("Definitions and assumptions"):
    st.markdown(
        """
        - **Cleaned order:** one delivered non-test row per `order_id`; city aliases fixed; timestamps converted to IST.
        - **Net GMV:** delivered GMV less linked refunds. Refund IDs ending `-R` are linked to their original order.
        - **Contribution:** 22% × (GMV − discounts + linked negative refunds) + delivery fee − rider cost − ₹7 packaging.
        - **Night store overhead:** ₹2,300 per enabled store-night since launch, including zero-order nights. For filtered views, fixed overhead is scoped by city/week and, if one arm is selected, allocated by that arm's assigned-user share within city.
        - **Experiment:** intention-to-treat; all assigned users stay in the denominator, including zero-order users.
        """
    )
st.caption("Source: supplied Zippto Night Owl v1.1 challenge bundle. Deadline shown in the brief: 27 Dec 2026, 11:59 PM IST.")
