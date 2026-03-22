"""
Task step 4 — run: python warehouse_payload_send_or_log.py

Suggested run order:
  1. python shopify_api.py  (Admin API client-credentials token; connectivity)
     Optional: python sample_data_scripts/create_sample_data.py
  2. python shopify_fetch_and_route_subset.py  (bounded orders + line items + routing)
  3. python warehouse_router_check.py  (uses warehouse_router.py — rules / edge cases)
  4. This file: python warehouse_payload_send_or_log.py  (log or POST warehouse payloads)

Sends, simulates (via printed request spec), or logs the exact JSON for the correct
warehouse endpoint after the same subset fetch + route_warehouse logic as the router module.

Aligns request shapes with vendor docs:
  - EU (ShipBob): GET channel list, then POST create order (Orders.CreateOrderModel).
  - US (DCL): POST api/v1/batches (batch + orders[] + lines[] per DCL sample).

Documentation pages referenced:
  - Shopify Admin GraphQL: https://shopify.dev/docs/api/admin-graphql
    (orders query — shopify_orders.ShopifyGraphQLClient.fetch_recent_orders)
  - ShipBob get channels: https://developer.shipbob.com/api/channels/get-channels
  - ShipBob create order: https://developer.shipbob.com/api/orders/create-order
  - DCL: https://api.dclcorp.com/
  - DCL POST batches: https://api.dclcorp.com/Help/Api/POST-api-v1-batches

Modes (--action):
  log   — print the exact HTTP method, URL, headers (secrets redacted), and JSON body (default).
  send  — perform the real POST (requires credentials; ShipBob also needs channel id from GET channel).
  channels — EU only: GET ShipBob channels (live auth); useful to obtain shipbob_channel_id.

Routing uses warehouse_router.route_warehouse (same rules as the rest of the project).

Routing (warehouse_router.route_warehouse): mixed EU-+US- on one order is UNROUTED; so is any mix of
EU-/US- SKUs with lines that are not EU- or US- (every line must be the same region prefix).
See warehouse_router.py.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# warehouse_router.py lives in 4_warehouse_router/; repo-root runs need it on sys.path
_root = Path(__file__).resolve().parent
_wr = _root / "4_warehouse_router"
if _wr.is_dir():
    sys.path.insert(0, str(_wr))

from dcl_client import DclClient
from shipbob_client import ShipBobClient
from shopify_orders import CLIENT_ID, CLIENT_SECRET, SHOP, ShopifyGraphQLClient
from warehouse_payload_from_order import (
    dcl_lines_from_order,
    dcl_shipping_address_from_order,
    ordered_date_calendar,
    shipbob_line_rows_from_order,
    shipbob_recipient_from_order,
    skus_on_order,
)
from warehouse_router import Warehouse, route_warehouse

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

DOC_REFERENCES = {
    "shopify_admin_graphql": "https://shopify.dev/docs/api/admin-graphql",
    "shipbob_get_channels": "https://developer.shipbob.com/api/channels/get-channels",
    "shipbob_create_order": "https://developer.shipbob.com/api/orders/create-order",
    "dcl_overview": "https://api.dclcorp.com/",
    "dcl_post_batches": "https://api.dclcorp.com/Help/Api/POST-api-v1-batches",
}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip(), 10)
    except ValueError:
        return default


def _redact_bearer(headers: dict[str, str]) -> dict[str, str]:
    out = dict(headers)
    auth = out.get("Authorization", "")
    if auth.startswith("Bearer ") and len(auth) > 20:
        out["Authorization"] = "Bearer ***"
    return out


def _intended_shipbob_create_order(
    shipbob: ShipBobClient, body: dict[str, Any]
) -> dict[str, Any]:
    token = os.getenv("SHIPBOB_ACCESS_TOKEN", "").strip()
    auth = f"Bearer {token}" if token else "Bearer <set SHIPBOB_ACCESS_TOKEN for live>"
    headers = {
        "Authorization": auth,
        "Content-Type": "application/json",
        "shipbob_channel_id": os.getenv("SHIPBOB_CHANNEL_ID", "").strip()
        or "<set SHIPBOB_CHANNEL_ID from GET channel — see get-channels doc>",
    }
    return {
        "documentation": DOC_REFERENCES["shipbob_create_order"],
        "endpoint": {"method": "POST", "url": shipbob.order_url},
        "headers": _redact_bearer(headers),
        "json_body": body,
    }


def _intended_dcl_batches(dcl: DclClient, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "documentation": DOC_REFERENCES["dcl_post_batches"],
        "endpoint": {"method": "POST", "url": dcl.batches_url},
        "headers": {"Content-Type": "application/json", "Authorization": "Basic ***"},
        "json_body": body,
    }


def _print_block(title: str, obj: Any) -> None:
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")
    print(json.dumps(obj, indent=2))


def main() -> None:
    p = argparse.ArgumentParser(
        description="Log or send warehouse payloads aligned with ShipBob + DCL API docs."
    )
    p.add_argument(
        "--action",
        choices=("log", "send", "channels"),
        default="log",
        help="log = print intended requests; send = POST; channels = ShipBob GET /channel only",
    )
    p.add_argument(
        "--jsonl-out",
        metavar="FILE",
        default=None,
        help="Append one JSON object per routed outbound request (for audits / CI).",
    )
    args = p.parse_args()

    if args.action == "channels":
        shipbob = ShipBobClient()
        token = os.getenv("SHIPBOB_ACCESS_TOKEN", "").strip()
        if not token:
            sys.exit("Set SHIPBOB_ACCESS_TOKEN for GET " + shipbob.channel_url)
        data = shipbob.get_channels()
        _print_block("ShipBob GET /channel (list channels)", data)
        print(
            "\nUse a channel id as SHIPBOB_CHANNEL_ID for POST create order "
            "(header shipbob_channel_id per create-order doc)."
        )
        return

    if not all([CLIENT_ID, CLIENT_SECRET, SHOP]):
        sys.exit("Set CLIENT_ID, CLIENT_SECRET, and SHOP in .env for Shopify fetch")

    dcl_account = os.getenv("DCL_ACCOUNT_NUMBER", "").strip() or "10501"

    days_back = max(1, _env_int("SHOPIFY_ORDERS_DAYS_BACK", 30))
    max_orders = max(1, _env_int("SHOPIFY_MAX_ORDERS", 50))
    page_size = min(250, max(1, _env_int("SHOPIFY_PAGE_SIZE", 25)))
    line_items_page = min(250, max(1, _env_int("SHOPIFY_LINE_ITEMS_PAGE_SIZE", 50)))

    shopify = ShopifyGraphQLClient()
    token = shopify.get_access_token()
    orders = shopify.fetch_recent_orders(
        token=token,
        days_back=days_back,
        max_orders=max_orders,
        page_size=page_size,
        line_items_first=line_items_page,
    )

    shipbob = ShipBobClient()
    dcl = DclClient()

    _print_block(
        "Documentation references (task §5)",
        {
            "shopify_graphql": {
                "url": DOC_REFERENCES["shopify_admin_graphql"],
                "operation": "orders query + order lineItems pagination (shopify_orders.py)",
            },
            "shipbob": {
                "get_channels": DOC_REFERENCES["shipbob_get_channels"],
                "create_order": DOC_REFERENCES["shipbob_create_order"],
            },
            "dcl": {
                "overview": DOC_REFERENCES["dcl_overview"],
                "post_batches": DOC_REFERENCES["dcl_post_batches"],
            },
        },
    )
    print(f"\nFetched {len(orders)} orders (subset). action={args.action}\n")

    jsonl_f = open(args.jsonl_out, "a", encoding="utf-8") if args.jsonl_out else None
    try:
        for order in orders:
            skus = skus_on_order(order)
            wh = route_warehouse(skus)
            print(f"Order {order.name} ({order.id}) -> {wh.value}  SKUs={skus or '[]'}")

            if wh == Warehouse.UNROUTED:
                print("  (no outbound payload: unrouted)\n")
                continue

            if wh == Warehouse.EU:
                recipient = shipbob_recipient_from_order(order)
                line_rows = shipbob_line_rows_from_order(order)
                body = shipbob.build_create_order_payload(
                    shopify_order_name=order.name,
                    shopify_order_id=order.id,
                    line_items=line_rows,
                    recipient=recipient,
                )
                spec = {
                    "shopify_order": order.name,
                    "warehouse": "EU/ShipBob",
                    "intended_request": _intended_shipbob_create_order(shipbob, body),
                }
                _print_block(f"ShipBob outbound — {order.name}", spec)
                if jsonl_f:
                    jsonl_f.write(json.dumps(spec, default=str) + "\n")
                if args.action == "send":
                    try:
                        r = shipbob.create_order(body, dry_run=False)
                        if r is not None:
                            print(f"  HTTP {r.status_code}: {r.text[:800]}")
                    except Exception as e:
                        print(f"  Error: {e}", file=sys.stderr)
                print()

            if wh == Warehouse.US:
                lines = dcl_lines_from_order(order)
                if not lines:
                    print("  (no DCL payload: no line items with SKUs)\n")
                    continue
                ship = dcl_shipping_address_from_order(order)
                try:
                    batch = dcl.build_batch_payload(
                        order_number=order.name.replace("#", "")[:50],
                        lines=lines,
                        shipping_address=ship,
                        account_number=dcl_account,
                        ordered_date=ordered_date_calendar(order),
                    )
                except ValueError as e:
                    print(f"  Error building batch: {e}", file=sys.stderr)
                    continue
                spec = {
                    "shopify_order": order.name,
                    "warehouse": "US/DCL",
                    "intended_request": _intended_dcl_batches(dcl, batch),
                }
                _print_block(f"DCL outbound — {order.name}", spec)
                if jsonl_f:
                    jsonl_f.write(json.dumps(spec, default=str) + "\n")
                if args.action == "send":
                    try:
                        r = dcl.post_batches(batch, dry_run=False)
                        if r is not None:
                            print(f"  HTTP {r.status_code}: {r.text[:800]}")
                    except Exception as e:
                        print(f"  Error: {e}", file=sys.stderr)
                print()
    finally:
        if jsonl_f:
            jsonl_f.close()


if __name__ == "__main__":
    main()
