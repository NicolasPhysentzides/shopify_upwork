"""
Map a Shopify OrderRow (from GraphQL) to warehouse API bodies documented by each 3PL.

Used by warehouse_payload_send_or_log.py (task step 4).

Documentation (task requirement — outbound warehouse APIs):
  - ShipBob list channels: https://developer.shipbob.com/api/channels/get-channels
    GET https://api.shipbob.com/{version}/channel
  - ShipBob create order: https://developer.shipbob.com/api/orders/create-order
    POST https://api.shipbob.com/{version}/order
  - DCL API overview: https://api.dclcorp.com/
  - DCL create batch: https://api.dclcorp.com/Help/Api/POST-api-v1-batches
"""

from __future__ import annotations

from typing import Any

from shopify_orders import OrderRow


def skus_on_order(order: OrderRow) -> list[str]:
    out: list[str] = []
    for li in order.line_items:
        out.extend(li.skus_for_routing())
    return out


def shipbob_recipient_from_order(order: OrderRow) -> dict[str, Any]:
    a = order.shipping_address
    if not a:
        return {
            "name": "Unknown Recipient",
            "email": order.email,
            "address": {
                "address1": "Address not provided",
                "city": "Unknown",
                "country": "US",
            },
        }
    name = (a.name or "").strip()
    if not name:
        name = f"{a.first_name or ''} {a.last_name or ''}".strip() or "Unknown Recipient"
    addr: dict[str, Any] = {
        "address1": (a.address1 or "Address not provided")[:200],
        "city": (a.city or "Unknown")[:100],
        "country": str(a.country_code or "US")[:2],
    }
    if a.address2:
        addr["address2"] = a.address2[:200]
    if a.province_code:
        addr["state"] = a.province_code[:50]
    if a.zip_code:
        addr["zip_code"] = a.zip_code[:20]
    out: dict[str, Any] = {"name": name[:200], "address": addr}
    if order.email:
        out["email"] = order.email
    if a.phone:
        out["phone_number"] = a.phone
    return out


def shipbob_line_rows_from_order(order: OrderRow) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for li in order.line_items:
        skus = li.skus_for_routing()
        if not skus:
            continue
        rows.append(
            {
                "reference_id": skus[0],
                "name": (li.title or skus[0] or "Item").strip()[:500],
                "quantity": max(1, int(li.quantity)),
            }
        )
    return rows


def dcl_shipping_address_from_order(order: OrderRow) -> dict[str, Any]:
    a = order.shipping_address
    if not a:
        return {
            "company": "—",
            "attention": "Unknown Recipient",
            "address1": "Address not provided",
            "city": "Unknown",
            "state_province": "NA",
            "postal_code": "00000",
            "country_code": "US",
        }
    name = (a.name or "").strip()
    if not name:
        name = f"{a.first_name or ''} {a.last_name or ''}".strip() or "Unknown Recipient"
    body: dict[str, Any] = {
        "company": ((a.company or "").strip() or "—")[:200],
        "attention": name[:200],
        "address1": (a.address1 or "Address not provided")[:200],
        "city": (a.city or "Unknown")[:100],
        "state_province": (a.province_code or "NA")[:10],
        "postal_code": (a.zip_code or "00000")[:20],
        "country_code": str(a.country_code or "US")[:2],
    }
    if a.address2:
        body["address2"] = a.address2[:200]
    if a.phone:
        body["phone"] = a.phone
    return body


def dcl_lines_from_order(order: OrderRow) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    n = 0
    for li in order.line_items:
        skus = li.skus_for_routing()
        if not skus:
            continue
        n += 1
        lines.append(
            {
                "line_number": n,
                "item_number": skus[0][:100],
                "description": (li.title or skus[0] or "Item")[:500],
                "quantity": max(1, int(li.quantity)),
            }
        )
    return lines


def ordered_date_calendar(order: OrderRow) -> str:
    # DCL samples use a calendar date; Shopify returns ISO 8601 — date part only.
    raw = (order.created_at or "").strip()
    return raw[:10] if len(raw) >= 10 else "1970-01-01"
