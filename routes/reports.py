"""Reports section: Pandas aggregations rendered as interactive Plotly charts."""
import io
from datetime import date, timedelta

from flask import Blueprint, Response, abort, render_template, request

from services import report_service
from utils.decorators import role_required
from utils.helpers import current_agent_id

bp = Blueprint("reports", __name__, url_prefix="/reports")
SECTIONS = {"property": "Property", "sales": "Sales", "rental": "Rental", "agent": "Agent", "payment": "Payment", "customer": "Customer"}


def _range():
    """Parse ?start=&end=; ignore bad values."""
    out = []
    for key in ("start", "end"):
        raw = request.args.get(key, "")
        try:
            date.fromisoformat(raw)
            out.append(raw)
        except ValueError:
            out.append(None)
    return out


@bp.get("/")
@role_required("Admin", "Agent")
def index():
    section = request.args.get("section", "sales")
    if section not in SECTIONS:
        abort(404)
    start, end = _range()
    report = report_service.build_report(section, start, end, current_agent_id())
    presets = {"Last 30 days": 30, "Last 90 days": 90, "Last 12 months": 365}
    today = date.today()
    preset_links = {label: (today - timedelta(days=d)).isoformat() for label, d in presets.items()}
    return render_template("reports/index.html", sections=SECTIONS, section=section, start=start or "", end=end or "",
                           report=report, preset_links=preset_links, today=today.isoformat())


@bp.get("/export/<section>.csv")
@role_required("Admin", "Agent")
def export(section):
    if section not in SECTIONS:
        abort(404)
    start, end = _range()
    df = report_service.build_report(section, start, end, current_agent_id())["df"].copy()
    # Neutralise spreadsheet formula injection in text cells.
    for c in df.select_dtypes(include="object").columns:
        df[c] = df[c].map(lambda v: "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={section}_report_{date.today().isoformat()}.csv"})
