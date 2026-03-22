"""
Run from repo root: python 3_subset_data/shopify_fetch_and_route_subset.py
Optional: -n N to cap orders, else SHOPIFY_MAX_ORDERS from .env or 5.

Documentation (what this flow actually uses):

Shopify
  https://shopify.dev/docs/apps/build/authentication-authorization/client-credentials-grant
    POST https://{shop}.myshopify.com/admin/oauth/access_token
  https://shopify.dev/docs/api/admin-graphql/latest
    POST https://{shop}.myshopify.com/admin/api/2026-01/graphql.json
  https://shopify.dev/docs/api/admin-graphql/latest/queries/orders
    Root.orders(first, query, after, sortKey: CREATED_AT, reverse); filter string uses
    https://shopify.dev/docs/api/usage/search-syntax (e.g. created_at:>='…' in shopify_orders).
  https://shopify.dev/docs/api/admin-graphql/latest/queries/order
    Follow-up order(id) { lineItems(...) } when line items paginate (ORDER_LINE_ITEMS_QUERY).

Warehouse HTTP is not called here — only local SKU rules in warehouse_router.route_warehouse.
Where EU/US shipments are sent in this repo (for reference):
  https://developer.shipbob.com/api/channels/get-channels  GET …/channel
  https://developer.shipbob.com/api/orders/create-order   POST …/order
  https://api.dclcorp.com/Help/Api/POST-api-v1-batches   POST api/v1/batches
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from shopify_orders import CLIENT_ID, CLIENT_SECRET, SHOP, ShopifyGraphQLClient
from warehouse_router import Warehouse, route_warehouse

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int((os.getenv(name) or "").strip() or default)
    except ValueError:
        return default


def main() -> None:
    if not CLIENT_ID or not CLIENT_SECRET or not SHOP:
        sys.exit("Set CLIENT_ID, CLIENT_SECRET, SHOP in .env")

    ap = argparse.ArgumentParser()
    ap.add_argument("-n", "--limit", type=int, default=None, metavar="N")
    args = ap.parse_args()

    cap = max(1, min(250, args.limit if args.limit is not None else _int("SHOPIFY_MAX_ORDERS", 5)))

    c = ShopifyGraphQLClient()
    orders = c.fetch_recent_orders(
        token=c.get_access_token(),
        days_back=30,
        max_orders=cap,
        page_size=25,
        line_items_first=50,
    )

    eu = us = unk = 0
    for o in orders:
        skus = [s for li in o.line_items for s in li.skus_for_routing()]
        w = route_warehouse(skus)
        if w == Warehouse.EU:
            eu += 1
        elif w == Warehouse.US:
            us += 1
        else:
            unk += 1
        label = "Unknown" if w == Warehouse.UNROUTED else w.value
        print(f"{o.name}\t{label}\t{skus or '[]'}")

    print(f"--- EU={eu} US={us} Unknown={unk} total={len(orders)} ---")


if __name__ == "__main__":
    main()
