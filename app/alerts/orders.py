"""Medicine order requests (demo partner only). Guardrails live here, in one place.

* only medicines on the patient's active prescription (the medicines table) can be ordered;
* quantity is positive and capped at ORDER_QTY_CAP;
* the caregiver is always told: an order waits on an alert (mode 'approval') or is placed and announced by an info alert
  (mode 'auto');
* every request and every status change is logged (ids and counts only, never words or names).

Nothing here commits: the caller owns the transaction.
"""

import json
import logging
import math
import sqlite3
from typing import Any

from app.adapters.pharmacy import DEMO_LABEL, PharmacyAdapter, default_adapter
from app.alerts.service import create_alert

log = logging.getLogger("nadi")

ORDER_QTY_CAP = 90.0
DEFAULT_ORDER_DAYS = 30
MODES = ("auto", "approval")
MODE_KEY = "order_mode"
PLACED_TEXT = f"Order placed · {DEMO_LABEL}"


class OrderRejected(ValueError):
    """A request the guardrails refuse."""


def get_mode(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (MODE_KEY,)).fetchone()
    return row["value"] if row and row["value"] in MODES else "approval"


def set_mode(conn: sqlite3.Connection, mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (MODE_KEY, mode))


def daily_qty(row: sqlite3.Row | dict[str, Any]) -> float:
    """Units taken per day: the stored daily_qty, else the sum of the schedule's counts (SOS and unsupported are 0)."""
    stored = row["daily_qty"]
    if stored:
        return float(stored)
    try:
        return float(sum(float(count) for _, count in json.loads(row["slots_json"] or "[]")))
    except (ValueError, TypeError):
        return 0.0


def default_qty(row: sqlite3.Row | dict[str, Any]) -> float:
    per_day = daily_qty(row)
    return float(min(ORDER_QTY_CAP, max(1, math.ceil(per_day * DEFAULT_ORDER_DAYS)))) if per_day else float(DEFAULT_ORDER_DAYS)


def resolve_medicine(conn: sqlite3.Connection, patient_id: int, medicine: int | str) -> sqlite3.Row:
    """The active medicines row for an id or a name (brand or matched brand), else OrderRejected."""
    if isinstance(medicine, int) or (isinstance(medicine, str) and medicine.isdigit()):
        row = conn.execute(
            "SELECT * FROM medicines WHERE id = ? AND patient_id = ? AND active = 1", (int(medicine), patient_id)
        ).fetchone()
    else:
        needle = str(medicine).strip().lower()
        row = conn.execute(
            "SELECT * FROM medicines WHERE patient_id = ? AND active = 1 AND (lower(brand) = ? OR lower(matched_brand) = ?)",
            (patient_id, needle, needle),
        ).fetchone()
    if row is None:
        raise OrderRejected("not a prescribed medicine")
    return row


def create_order_request(
    conn: sqlite3.Connection,
    patient: dict[str, Any],
    medicine: int | str,
    qty: float | None,
    now_iso: str,
    *,
    alert_id: int | None = None,
    mode: str | None = None,
    adapter: PharmacyAdapter | None = None,
) -> dict[str, Any]:
    """Record an order for a prescribed medicine. Pending until the caregiver approves, or placed at once in mode 'auto'."""
    patient_id = int(patient.get("id") or 1)
    row = resolve_medicine(conn, patient_id, medicine)
    qty = default_qty(row) if qty is None else float(qty)
    if not 0 < qty <= ORDER_QTY_CAP:
        log.info("order refused: quantity out of range medicine_id=%s", row["id"])
        raise OrderRejected(f"quantity must be between 1 and {int(ORDER_QTY_CAP)}")
    mode = mode or get_mode(conn)
    cur = conn.execute(
        "INSERT INTO orders (patient_id, medicine_id, qty, mode, status, partner, created_at, alert_id) "
        "VALUES (?, ?, ?, ?, 'pending', 'DEMO', ?, ?)",
        (patient_id, row["id"], qty, mode, now_iso, alert_id),
    )
    order_id = int(cur.lastrowid)
    log.info("order requested id=%s medicine_id=%s qty=%s mode=%s", order_id, row["id"], qty, mode)
    out = {"id": order_id, "medicine_id": row["id"], "qty": qty, "mode": mode, "status": "pending"}
    if mode == "auto":
        place(conn, order_id, adapter)
        out["status"] = "placed"
        if alert_id is None:  # the caregiver is always told, even when nothing waits on them
            name = row["matched_brand"] or row["brand"]
            alert = create_alert(conn, type="refill", severity="info", title="Refill ordered", now_iso=now_iso,
                                 body=f"{name}: {int(qty)} ordered automatically ({DEMO_LABEL}).", subject=f"order-{order_id}",
                                 patient_id=patient_id)
            conn.execute("UPDATE orders SET alert_id = ? WHERE id = ?", (alert.id, order_id))
            out["alert_id"] = alert.id
    return out


def place(conn: sqlite3.Connection, order_id: int, adapter: PharmacyAdapter | None = None) -> bool:
    """Send one pending order to the partner (the demo one). True when this call placed it."""
    order = conn.execute(
        "SELECT o.*, COALESCE(m.matched_brand, m.brand) AS name FROM orders o LEFT JOIN medicines m ON m.id = o.medicine_id "
        "WHERE o.id = ? AND o.status = 'pending'",
        (order_id,),
    ).fetchone()
    if order is None:
        return False
    receipt = (adapter or default_adapter()).place_order(order["name"] or "", order["qty"])
    conn.execute(
        "UPDATE orders SET status = 'placed', partner = ?, amount = ? WHERE id = ?", (receipt.partner, receipt.amount, order_id)
    )
    log.info("order placed id=%s partner=%s", order_id, receipt.partner)
    return True


def apply_alert_action(conn: sqlite3.Connection, alert_id: int, action: str, adapter: PharmacyAdapter | None = None) -> dict[str, Any]:
    """approve places the alert's pending orders (DEMO), skip marks them skipped. Other actions touch nothing."""
    ids = [r["id"] for r in conn.execute("SELECT id FROM orders WHERE alert_id = ? AND status = 'pending'", (alert_id,))]
    placed = 0
    if action == "approve":
        placed = sum(1 for order_id in ids if place(conn, order_id, adapter))
    elif action == "skip":
        for order_id in ids:
            conn.execute("UPDATE orders SET status = 'skipped' WHERE id = ?", (order_id,))
            log.info("order skipped id=%s", order_id)
    return {"orders": len(ids), "placed": placed, "text": PLACED_TEXT if placed else None}
