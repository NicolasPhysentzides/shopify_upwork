"""
delete_sample_data.py — Removes products and orders created by create_sample_data.py
from the Shopify dev store (sample_data_scripts/).

Run from repo root (uses .env in project root):
  python sample_data_scripts/delete_sample_data.py

Matching rules (avoids deleting unrelated data):
  - Orders: customer email seed-test@example.com AND (
      any line-item SKU in the seed SKU set, OR order note matches a known scenario
      string from orderCreate in create_sample_data.py)
  - Products: catalog search for the eight seed SKUs (single OR query)

Required API scopes:
  - read_orders, write_orders — list and orderDelete
  - read_products, write_products — list and productDelete

Environment: same as create_sample_data.py — CLIENT_ID, CLIENT_SECRET, SHOP in .env.
"""

from __future__ import annotations

import os
import sys
import json
import requests
from dotenv import load_dotenv

load_dotenv()

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")
SHOP = os.getenv("SHOP")

if not all([CLIENT_ID, CLIENT_SECRET, SHOP]):
    sys.exit("Missing CLIENT_ID, CLIENT_SECRET or SHOP in .env")

SHOP_DOMAIN = f"{SHOP}.myshopify.com"
API_VERSION = "2026-01"
GRAPHQL_URL = f"https://{SHOP_DOMAIN}/admin/api/{API_VERSION}/graphql.json"

SEED_EMAIL = "seed-test@example.com"

# Variant SKUs assigned in create_sample_data.py (must stay in sync for safe deletes)
SEED_SKUS: frozenset[str] = frozenset({
    "EU-WIDGET-01",
    "EU-GADGET-02",
    "EU-PART-03",
    "US-WIDGET-01",
    "US-GADGET-02",
    "US-PART-03",
    "UNKNOWN-001",
    "UNKNOWN-002",
})

# orderCreate stores these as order notes (identifies seed orders when present)
SEED_ORDER_NOTES: frozenset[str] = frozenset({
    "1. EU only (single item)",
    "2. EU only (multiple items)",
    "3. US only (single item)",
    "4. US only (multiple items)",
    "5. Mixed EU+US (unrouted — EU+US)",
    # legacy order note from older seeder versions
    "5. Mixed EU+US (EU takes priority)",
    "6. Mixed EU+US+Unknown (unrouted — EU+US)",
    # legacy order note from older seeder versions
    "6. Mixed EU+US+Unknown (EU takes priority)",
    "7. US+Unknown (US takes priority)",
    "8. Unknown only (edge case)",
    "9. Large EU order (high quantities)",
    "10. Large mixed order (all SKU types)",
})


def get_access_token() -> str:
    url = f"https://{SHOP_DOMAIN}/admin/oauth/access_token"
    resp = requests.post(url, data={
        "grant_type": "client_credentials",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    })
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        sys.exit(f"Failed to get access token: {resp.text}")
    print("OK Got access token")
    return token


def gql(token: str, query: str, variables: dict | None = None) -> dict:
    headers = {
        "Content-Type": "application/json",
        "X-Shopify-Access-Token": token,
    }
    payload: dict = {"query": query}
    if variables is not None:
        payload["variables"] = variables

    resp = requests.post(GRAPHQL_URL, json=payload, headers=headers)
    resp.raise_for_status()
    data = resp.json()

    if "errors" in data:
        raise RuntimeError(
            f"GraphQL errors: {json.dumps(data['errors'], indent=2)}")

    return data


def _line_item_skus(node: dict) -> set[str]:
    li = node.get("lineItems") or {}
    out: set[str] = set()
    for n in li.get("nodes") or []:
        sku = n.get("sku") or (n.get("variant") or {}).get("sku")
        if sku:
            out.add(sku)
    for edge in li.get("edges") or []:
        n = edge.get("node") or {}
        sku = n.get("sku") or (n.get("variant") or {}).get("sku")
        if sku:
            out.add(sku)
    return out


def _order_is_seed(node: dict) -> bool:
    email = (node.get("email") or "").strip().lower()
    if email != SEED_EMAIL.lower():
        return False
    if _line_item_skus(node) & SEED_SKUS:
        return True
    note = (node.get("note") or "").strip()
    return note in SEED_ORDER_NOTES


ORDERS_PAGE = """
query ordersPage($q: String!, $after: String) {
  orders(first: 50, query: $q, after: $after) {
    pageInfo {
      hasNextPage
      endCursor
    }
    edges {
      node {
        id
        name
        email
        note
        lineItems(first: 50) {
          nodes {
            sku
            variant {
              sku
            }
          }
        }
      }
    }
  }
}
"""

PRODUCTS_PAGE = """
query productsPage($q: String!, $after: String) {
  products(first: 50, query: $q, after: $after) {
    pageInfo {
      hasNextPage
      endCursor
    }
    edges {
      node {
        id
        title
      }
    }
  }
}
"""

ORDER_DELETE = """
mutation orderDelete($orderId: ID!) {
  orderDelete(orderId: $orderId) {
    deletedId
    userErrors {
      field
      message
      code
    }
  }
}
"""

PRODUCT_DELETE = """
mutation productDelete($input: ProductDeleteInput!) {
  productDelete(input: $input) {
    deletedProductId
    userErrors {
      field
      message
    }
  }
}
"""


def delete_seed_orders(token: str) -> int:
    q = f"email:{SEED_EMAIL}"
    cursor: str | None = None
    deleted = 0
    while True:
        data = gql(token, ORDERS_PAGE, {"q": q, "after": cursor})
        conn = data["data"]["orders"]
        for edge in conn["edges"]:
            node = edge["node"]
            if not _order_is_seed(node):
                continue
            oid = node["id"]
            d = gql(token, ORDER_DELETE, {"orderId": oid})
            payload = d["data"]["orderDelete"]
            uerr = payload["userErrors"]
            if uerr:
                print(f"  ! orderDelete {node.get('name', oid)}: {uerr}")
                continue
            if payload.get("deletedId"):
                print(f"  - Deleted order {node.get('name', '')} ({oid})")
                deleted += 1
        page = conn["pageInfo"]
        if not page["hasNextPage"]:
            break
        cursor = page["endCursor"]
    return deleted


def delete_seed_products(token: str) -> int:
    q = " OR ".join(f"sku:{s}" for s in sorted(SEED_SKUS))
    cursor: str | None = None
    seen: set[str] = set()
    deleted = 0
    while True:
        data = gql(token, PRODUCTS_PAGE, {"q": q, "after": cursor})
        conn = data["data"]["products"]
        for edge in conn["edges"]:
            node = edge["node"]
            pid = node["id"]
            if pid in seen:
                continue
            seen.add(pid)
            d = gql(token, PRODUCT_DELETE, {"input": {"id": pid}})
            payload = d["data"]["productDelete"]
            uerr = payload["userErrors"]
            if uerr:
                print(f"  ! productDelete {node.get('title', pid)}: {uerr}")
                continue
            if payload.get("deletedProductId"):
                print(f"  - Deleted product {node.get('title', '')} ({pid})")
                deleted += 1
        page = conn["pageInfo"]
        if not page["hasNextPage"]:
            break
        cursor = page["endCursor"]
    return deleted


def main() -> None:
    print(f"\n=== Unseed store: {SHOP_DOMAIN} ===\n")
    print("This removes seed orders (email + SKU/note match) and seed products (SKU search).\n")

    token = get_access_token()

    print("\n[1/2] Deleting seed orders...")
    n_orders = delete_seed_orders(token)
    print(f"  ({n_orders} order(s) removed)")

    print("\n[2/2] Deleting seed products...")
    n_products = delete_seed_products(token)
    print(f"  ({n_products} product(s) removed)")

    print("\n=== Unseed complete ===\n")


if __name__ == "__main__":
    main()
