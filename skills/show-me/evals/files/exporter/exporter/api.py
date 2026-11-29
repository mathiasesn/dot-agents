from exporter.db import fetch_rows
from exporter.export import rows_to_csv


def export_endpoint(user_id):
    """GET /export/<user_id>. Returns (status, headers, body)."""
    rows = fetch_rows(user_id)
    if not rows:
        return 404, {}, "no orders"
    headers = {"Content-Disposition": f"attachment; filename=orders-{user_id}.csv"}
    return 200, headers, rows_to_csv(rows)
