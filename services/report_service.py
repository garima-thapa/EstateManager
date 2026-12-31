"""Analytics layer: SQLite -> Pandas DataFrames -> Plotly figures.

Every public function accepts `agent_id`; when set, the data is limited to that agent's own deals
so agents can use the same reports without seeing company-wide figures.
"""
from datetime import date

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from flask import current_app

from database import get_db
from services.transaction_service import rental_months
from utils.helpers import SCOPES

COLORS = ["#1d6a72", "#b98a2e", "#3c8dbc", "#7a5195", "#d1495b", "#4f9d69", "#8d99ae", "#e07a5f"]
STATUS_COLORS = {"Available": "#4f9d69", "Reserved": "#b98a2e", "Sold": "#1d6a72", "Rented": "#7a5195"}


# ------------------------------------------------------------------------------ plumbing
def _df(sql, params=None):
    return pd.read_sql_query(sql, get_db(), params=params or {})


def _money(v):
    return f"{current_app.config['CURRENCY']}{(v or 0):,.0f}"


def _range(column, start, end, params):
    """Return an 'AND ...' fragment for an optional date range and fill `params`."""
    sql = ""
    if start:
        sql += f" AND {column} >= :start"
        params["start"] = start
    if end:
        sql += f" AND {column} <= :end"
        params["end"] = end
    return sql


def _agent(column, agent_id, params):
    if agent_id:
        params["aid"] = agent_id
        return f" AND {column} = :aid"
    return ""


def _html(fig, height=340):
    fig.update_layout(
        template="plotly_white", height=height, margin=dict(l=40, r=20, t=30, b=40),
        font=dict(family="Public Sans, system-ui, sans-serif", size=12), colorway=COLORS,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )
    return fig.to_html(full_html=False, include_plotlyjs=False, config={"displaylogo": False, "responsive": True})


def _empty(message="No data for this period"):
    fig = go.Figure()
    fig.add_annotation(text=message, showarrow=False, font=dict(size=14, color="#8a9aa0"))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return _html(fig, 260)


def _month(series):
    return series.astype(str).str.slice(0, 7)


def _table(df, money_cols=()):
    if df.empty:
        return ""
    show = df.copy()
    for c in money_cols:
        show[c] = show[c].map(lambda v: f"{v:,.2f}")
    return show.to_html(index=False, classes="table table-sm table-striped align-middle", border=0, justify="left")


# ------------------------------------------------------------------------------ outstanding / KPIs
def outstanding_balance(agent_id=None):
    """Money still due across active bookings, completed sales and active rentals."""
    p, a = {}, ""
    if agent_id:
        p["aid"], a = agent_id, " AND agent_id = :aid"
    booking = _df(
        "SELECT b.booking_id, b.booking_amount AS due, COALESCE(SUM(py.amount),0) AS paid FROM bookings b "
        "LEFT JOIN payments py ON py.transaction_type='Booking' AND py.transaction_id=b.booking_id AND py.status='Completed' "
        f"WHERE b.booking_status IN ('Pending','Confirmed') {a.replace('agent_id', 'b.agent_id')} GROUP BY b.booking_id", p)
    sales = _df(f"SELECT remaining_amount FROM sales WHERE sale_status='Completed' {a}", p)
    rentals = _df(
        "SELECT r.rental_id, r.security_deposit, r.monthly_rent, r.start_date, r.end_date, COALESCE(SUM(py.amount),0) AS paid "
        "FROM rentals r LEFT JOIN payments py ON py.transaction_type='Rental' AND py.transaction_id=r.rental_id AND py.status='Completed' "
        f"WHERE r.rental_status='Active' {a.replace('agent_id', 'r.agent_id')} GROUP BY r.rental_id", p)
    total = max(0.0, float((booking["due"] - booking["paid"]).clip(lower=0).sum())) if not booking.empty else 0.0
    total += float(sales["remaining_amount"].sum()) if not sales.empty else 0.0
    if not rentals.empty:
        rentals["due"] = rentals.apply(
            lambda r: r.security_deposit + r.monthly_rent * rental_months(r.start_date, r.end_date), axis=1)
        total += float((rentals["due"] - rentals["paid"]).clip(lower=0).sum())
    return round(total, 2)


def kpis(agent_id=None):
    db, p = get_db(), {}
    a = _agent("agent_id", agent_id, p)
    status = {r["status"]: r["n"] for r in db.execute(
        f"SELECT status, COUNT(*) n FROM properties WHERE 1=1 {a} GROUP BY status", p)}
    pay_scope, pay_p = (SCOPES["payments"].format(a=""), {"aid": agent_id}) if agent_id else ("1=1", {})
    cust_scope, cust_p = (SCOPES["customers"].format(a=""), {"aid": agent_id}) if agent_id else ("1=1", {})
    owners = (db.execute("SELECT COUNT(DISTINCT owner_id) FROM properties WHERE agent_id=?", (agent_id,)).fetchone()[0]
              if agent_id else db.execute("SELECT COUNT(*) FROM owners").fetchone()[0])
    visits = db.execute(
        f"SELECT COUNT(*) FROM visits WHERE status='Scheduled' AND visit_date >= :d {a}", {**p, "d": date.today().isoformat()}
    ).fetchone()[0]
    return {
        "total": sum(status.values()),
        "available": status.get("Available", 0), "reserved": status.get("Reserved", 0),
        "sold": status.get("Sold", 0), "rented": status.get("Rented", 0),
        "owners": owners,
        "customers": db.execute(f"SELECT COUNT(*) FROM customers WHERE {cust_scope}", cust_p).fetchone()[0],
        "agents": db.execute("SELECT COUNT(*) FROM agents WHERE status='Active'").fetchone()[0],
        "visits": visits,
        "payments": db.execute(
            f"SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='Completed' AND {pay_scope}", pay_p).fetchone()[0],
        "outstanding": outstanding_balance(agent_id),
        "commissions": db.execute(
            f"SELECT COALESCE(SUM(commission_amount),0) FROM commissions WHERE 1=1 {a}", p).fetchone()[0],
    }


# ------------------------------------------------------------------------------ dashboard charts
def dashboard_charts(agent_id=None):
    out = {}
    p = {}
    a = _agent("agent_id", agent_id, p)
    props = _df(f"SELECT status, property_type FROM properties WHERE 1=1 {a}", p)
    if props.empty:
        out["status"] = _empty()
    else:
        by = props.groupby("status").size().reset_index(name="count")
        fig = px.pie(by, names="status", values="count", hole=0.55, color="status",
                     color_discrete_map=STATUS_COLORS)
        fig.update_traces(textinfo="value+label")
        out["status"] = _html(fig)

    p = {}
    a = _agent("agent_id", agent_id, p)
    sales = _df(f"SELECT sale_date, sale_price FROM sales WHERE sale_status='Completed' {a}", p)
    if sales.empty:
        out["sales"] = _empty()
    else:
        sales["month"] = _month(sales["sale_date"])
        m = sales.groupby("month").agg(revenue=("sale_price", "sum"), deals=("sale_price", "size")).reset_index()
        fig = px.bar(m, x="month", y="revenue", hover_data={"deals": True}, labels={"revenue": "Sales value", "month": ""})
        out["sales"] = _html(fig)

    p = {}
    scope, sp = (SCOPES["payments"].format(a=""), {"aid": agent_id}) if agent_id else ("1=1", {})
    pays = _df(f"SELECT payment_date, amount, transaction_type FROM payments WHERE status='Completed' AND {scope}", sp)
    if pays.empty:
        out["payments"] = _empty()
    else:
        pays["month"] = _month(pays["payment_date"])
        m = pays.groupby(["month", "transaction_type"])["amount"].sum().reset_index()
        fig = px.area(m, x="month", y="amount", color="transaction_type", labels={"amount": "Collected", "month": "", "transaction_type": ""})
        out["payments"] = _html(fig)
    return out


# ------------------------------------------------------------------------------ report sections
def build_report(section, start=None, end=None, agent_id=None):
    builders = {"property": _property_report, "sales": _sales_report, "rental": _rental_report,
                "agent": _agent_report, "payment": _payment_report, "customer": _customer_report}
    return builders[section](start, end, agent_id)


def _result(stats, charts, df, money_cols=()):
    return {"stats": stats, "charts": charts, "table": _table(df, money_cols), "df": df}


def _property_report(start, end, agent_id):
    p = {}
    sql = ("SELECT p.property_id, p.title, p.property_type, p.category, p.location, p.price, p.area, p.status, "
           "p.listing_date, a.full_name AS agent FROM properties p JOIN agents a ON a.agent_id = p.agent_id WHERE 1=1")
    sql += _range("p.listing_date", start, end, p) + _agent("p.agent_id", agent_id, p)
    df = _df(sql, p)
    if df.empty:
        return _result([("Listings", "0")], [("Properties", _empty())], df)
    df["price_per_sqft"] = (df["price"] / df["area"]).round(2)
    sale = df[df["category"] == "For Sale"]
    stats = [("Listings", f"{len(df)}"), ("Available", f"{(df.status == 'Available').sum()}"),
             ("Avg. sale price", _money(sale["price"].mean() if not sale.empty else 0)),
             ("Avg. area", f"{df['area'].mean():,.0f} sq ft")]
    by_type = df.groupby(["property_type", "status"]).size().reset_index(name="count")
    f1 = px.bar(by_type, x="property_type", y="count", color="status", color_discrete_map=STATUS_COLORS,
                labels={"property_type": "", "count": "Properties", "status": ""})
    by_loc = df.groupby("location")["price"].mean().sort_values(ascending=False).head(10).reset_index()
    f2 = px.bar(by_loc, x="price", y="location", orientation="h", labels={"price": "Average price", "location": ""})
    f2.update_yaxes(autorange="reversed")
    f3 = px.scatter(df, x="area", y="price", color="property_type", hover_name="title",
                    labels={"area": "Area (sq ft)", "price": "Price", "property_type": ""})
    charts = [("Inventory by type and status", _html(f1)), ("Average price by location (top 10)", _html(f2)),
              ("Price vs. area", _html(f3))]
    return _result(stats, charts, df, ("price",))


def _sales_report(start, end, agent_id):
    p = {}
    sql = ("SELECT s.sale_id, s.sale_date, p.title, p.property_type, p.location, a.full_name AS agent, "
           "s.sale_price, s.amount_paid, s.remaining_amount, s.payment_status "
           "FROM sales s JOIN properties p ON p.property_id=s.property_id JOIN agents a ON a.agent_id=s.agent_id "
           "WHERE s.sale_status='Completed'")
    sql += _range("s.sale_date", start, end, p) + _agent("s.agent_id", agent_id, p)
    df = _df(sql, p)
    if df.empty:
        return _result([("Sales", "0")], [("Sales trend", _empty())], df)
    df["month"] = _month(df["sale_date"])
    stats = [("Deals closed", f"{len(df)}"), ("Sales value", _money(df.sale_price.sum())),
             ("Average deal", _money(df.sale_price.mean())), ("Collected", _money(df.amount_paid.sum())),
             ("Outstanding", _money(df.remaining_amount.sum()))]
    m = df.groupby("month").agg(revenue=("sale_price", "sum"), deals=("sale_id", "count")).reset_index()
    f1 = go.Figure()
    f1.add_bar(x=m["month"], y=m["revenue"], name="Sales value")
    f1.add_scatter(x=m["month"], y=m["deals"], name="Deals", yaxis="y2", mode="lines+markers")
    f1.update_layout(yaxis2=dict(overlaying="y", side="right", title="Deals", showgrid=False))
    t = df.groupby("property_type")["sale_price"].sum().reset_index()
    f2 = px.pie(t, names="property_type", values="sale_price", hole=0.45)
    l = df.groupby("location")["sale_price"].sum().sort_values(ascending=False).head(8).reset_index()
    f3 = px.bar(l, x="location", y="sale_price", labels={"sale_price": "Sales value", "location": ""})
    charts = [("Monthly sales value and deal count", _html(f1)), ("Sales by property type", _html(f2)),
              ("Top locations by sales value", _html(f3))]
    return _result(stats, charts, df.drop(columns="month"), ("sale_price", "amount_paid", "remaining_amount"))


def _rental_report(start, end, agent_id):
    p = {}
    sql = ("SELECT r.rental_id, p.title, p.property_type, p.location, a.full_name AS agent, r.monthly_rent, "
           "r.security_deposit, r.start_date, r.end_date, r.rental_status, r.payment_status "
           "FROM rentals r JOIN properties p ON p.property_id=r.property_id JOIN agents a ON a.agent_id=r.agent_id WHERE 1=1")
    sql += _range("r.start_date", start, end, p) + _agent("r.agent_id", agent_id, p)
    df = _df(sql, p)
    if df.empty:
        return _result([("Rentals", "0")], [("Rental income", _empty())], df)
    active = df[df.rental_status == "Active"]
    stats = [("Rentals started", f"{len(df)}"), ("Active", f"{len(active)}"),
             ("Monthly rent roll", _money(active.monthly_rent.sum())), ("Average rent", _money(df.monthly_rent.mean())),
             ("Deposits held", _money(active.security_deposit.sum()))]
    pp = {}
    scope, sp = (SCOPES["payments"].format(a=""), {"aid": agent_id}) if agent_id else ("1=1", {})
    inc = _df(f"SELECT payment_date, amount FROM payments WHERE transaction_type='Rental' AND status='Completed' AND {scope}"
              + _range("payment_date", start, end, pp), {**sp, **pp})
    if inc.empty:
        f1 = _empty()
    else:
        inc["month"] = _month(inc["payment_date"])
        f1 = _html(px.bar(inc.groupby("month")["amount"].sum().reset_index(), x="month", y="amount",
                          labels={"amount": "Rental income collected", "month": ""}))
    t = df.groupby("property_type")["monthly_rent"].mean().reset_index()
    f2 = px.bar(t, x="property_type", y="monthly_rent", labels={"monthly_rent": "Average monthly rent", "property_type": ""})
    f3 = px.pie(df.groupby("rental_status").size().reset_index(name="n"), names="rental_status", values="n", hole=0.45)
    charts = [("Rental income collected per month", f1), ("Average rent by property type", _html(f2)),
              ("Rentals by status", _html(f3))]
    return _result(stats, charts, df, ("monthly_rent", "security_deposit"))


def _agent_report(start, end, agent_id):
    p = {}
    ag = " AND a.agent_id = :aid" if agent_id else ""
    if agent_id:
        p["aid"] = agent_id
    agents = _df(f"SELECT a.agent_id, a.full_name AS agent, a.commission_rate FROM agents a WHERE 1=1 {ag}", p)
    if agents.empty:
        return _result([("Agents", "0")], [("Agent performance", _empty())], agents)
    pr = {}
    sales = _df("SELECT agent_id, COUNT(*) AS sales, COALESCE(SUM(sale_price),0) AS sales_value FROM sales "
                "WHERE sale_status='Completed'" + _range("sale_date", start, end, pr) + " GROUP BY agent_id", pr)
    pr = {}
    rent = _df("SELECT agent_id, COUNT(*) AS rentals, COALESCE(SUM(monthly_rent),0) AS monthly_rent_value FROM rentals "
               "WHERE rental_status<>'Cancelled'" + _range("start_date", start, end, pr) + " GROUP BY agent_id", pr)
    pr = {}
    com = _df("SELECT agent_id, COALESCE(SUM(commission_amount),0) AS commission FROM commissions WHERE 1=1"
              + _range("created_date", start, end, pr) + " GROUP BY agent_id", pr)
    pr = {}
    vis = _df("SELECT agent_id, COUNT(*) AS visits FROM visits WHERE status='Completed'"
              + _range("visit_date", start, end, pr) + " GROUP BY agent_id", pr)
    df = agents
    for part in (sales, rent, com, vis):
        df = df.merge(part, on="agent_id", how="left")
    df = df.fillna(0).drop(columns="agent_id")
    df["deals"] = df["sales"] + df["rentals"]
    df["visit_to_deal_%"] = (df["deals"] / df["visits"].where(df["visits"] > 0) * 100).round(1).fillna(0)
    df = df.sort_values("sales_value", ascending=False).reset_index(drop=True)
    df.insert(0, "rank", range(1, len(df) + 1))
    top = df.iloc[0]
    stats = [("Agents", f"{len(df)}"), ("Deals", f"{int(df.deals.sum())}"), ("Sales value", _money(df.sales_value.sum())),
             ("Top agent", top["agent"]), ("Commissions", _money(df.commission.sum()))]
    f1 = px.bar(df, x="agent", y="sales_value", hover_data=["sales", "rentals"], labels={"sales_value": "Sales value", "agent": ""})
    f2 = px.bar(df, x="agent", y=["sales", "rentals"], barmode="group", labels={"value": "Deals", "agent": "", "variable": ""})
    f3 = px.bar(df, x="agent", y="commission", labels={"commission": "Commission earned", "agent": ""})
    charts = [("Sales value by agent (ranking)", _html(f1)), ("Deals closed", _html(f2)), ("Commission earned", _html(f3))]
    return _result(stats, charts, df, ("sales_value", "monthly_rent_value", "commission"))


def _payment_report(start, end, agent_id):
    scope, sp = (SCOPES["payments"].format(a=""), {"aid": agent_id}) if agent_id else ("1=1", {})
    p = {}
    sql = ("SELECT payment_id, reference_no, payment_date, transaction_type, payment_method, amount, status "
           f"FROM payments WHERE {scope}") + _range("payment_date", start, end, p)
    df = _df(sql, {**sp, **p})
    if df.empty:
        return _result([("Payments", "0")], [("Collections", _empty())], df)
    done = df[df.status == "Completed"]
    # Collection rate: collected vs. due on sales completed in the period (+ all-time bookings/rentals paid)
    q = {}
    sales = _df("SELECT sale_price, amount_paid FROM sales WHERE sale_status='Completed'"
                + _range("sale_date", start, end, q) + _agent("agent_id", agent_id, q), q)
    rate = (sales.amount_paid.sum() / sales.sale_price.sum() * 100) if not sales.empty and sales.sale_price.sum() else 0
    stats = [("Payments", f"{len(df)}"), ("Collected", _money(done.amount.sum())),
             ("Average payment", _money(done.amount.mean() if not done.empty else 0)),
             ("Sales collection rate", f"{rate:.1f}%"), ("Pending / failed", f"{(df.status != 'Completed').sum()}")]
    done = done.assign(month=_month(done["payment_date"]))
    f1 = px.bar(done.groupby(["month", "transaction_type"])["amount"].sum().reset_index(), x="month", y="amount",
                color="transaction_type", labels={"amount": "Collected", "month": "", "transaction_type": ""})
    f2 = px.pie(done.groupby("payment_method")["amount"].sum().reset_index(), names="payment_method", values="amount", hole=0.45)
    gauge = go.Figure(go.Indicator(mode="gauge+number", value=round(rate, 1), number={"suffix": "%"},
                                   title={"text": "Sales collection rate"},
                                   gauge={"axis": {"range": [0, 100]}, "bar": {"color": COLORS[0]}}))
    charts = [("Collections per month", _html(f1)), ("By payment method", _html(f2)), ("Collection rate", _html(gauge, 300))]
    return _result(stats, charts, df, ("amount",))


def _customer_report(start, end, agent_id):
    scope, sp = (SCOPES["customers"].format(a=""), {"aid": agent_id}) if agent_id else ("1=1", {})
    p = {}
    df = _df("SELECT customer_id, full_name, customer_type, preferred_location, preferred_property_type, "
             f"min_budget, max_budget, registration_date FROM customers WHERE {scope}" + _range("registration_date", start, end, p),
             {**sp, **p})
    if df.empty:
        return _result([("Customers", "0")], [("Customers", _empty())], df)
    stats = [("Customers", f"{len(df)}"), ("Buyers / both", f"{df.customer_type.isin(['Buyer', 'Both']).sum()}"),
             ("Tenants / both", f"{df.customer_type.isin(['Tenant', 'Both']).sum()}"),
             ("Avg. max budget", _money(df.max_budget.mean() if df.max_budget.notna().any() else 0))]
    f1 = px.pie(df.groupby("customer_type").size().reset_index(name="n"), names="customer_type", values="n", hole=0.45)
    reg = df.assign(month=_month(df["registration_date"])).groupby("month").size().reset_index(name="customers")
    f2 = px.bar(reg, x="month", y="customers", labels={"month": ""})
    loc = df.dropna(subset=["preferred_location"]).groupby("preferred_location").size().sort_values(ascending=False).head(8).reset_index(name="n")
    f3 = px.bar(loc, x="preferred_location", y="n", labels={"preferred_location": "", "n": "Customers"}) if not loc.empty else None
    charts = [("Customers by type", _html(f1)), ("New customers per month", _html(f2)),
              ("Most requested locations", _html(f3) if f3 else _empty())]
    return _result(stats, charts, df, ("min_budget", "max_budget"))
