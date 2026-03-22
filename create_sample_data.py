"""
create_sample_data.py — Seeds the Shopify dev store with products and orders for the
warehouse routing exercise (sample_data_scripts/).

Run from repo root (uses .env in project root):
  python sample_data_scripts/create_sample_data.py

Next: shopify_fetch_and_route_subset.py (step 2), warehouse_router_check.py (step 3),
warehouse_payload_send_or_log.py (step 4). To remove seeded data: delete_sample_data.py

Shopify 2026-01 product creation flow:
  1. productCreate — creates the product; Shopify auto-creates a default variant
  2. productVariantsBulkUpdate — sets price and SKU (SKU via inventoryItem on bulk input;
     productVariantUpdate was removed from the Admin API)

Products created:
  - EU-WIDGET-01, EU-GADGET-02, EU-PART-03   → EU- prefix (ShipBob path in router)
  - US-WIDGET-01, US-GADGET-02, US-PART-03   → US- prefix (DCL path in router)
  - UNKNOWN-001, UNKNOWN-002               → no EU-/US- prefix (routing edge case)

Orders created (10 total), aligned with warehouse_router rules (mixed EU-+US- → UNROUTED):
  1.  EU only (single item)
  2.  EU only (multiple EU items)
  3.  US only (single item)
  4.  US only (multiple US items)
  5.  Mixed EU + US → unrouted (ambiguous)
  6.  Mixed EU + US + Unknown → unrouted (ambiguous)
  7.  US + Unknown → US warehouse (no EU- SKUs on the order)
  8.  Unknown only → unrouted (no EU-/US- prefix)
  9.  Large EU order (high quantities)
  10. Large mixed order (all SKU types) → unrouted (EU+US)

Orders API — configure the custom app with at least one of:
  - write_orders — orderCreate (preferred)
  - write_draft_orders — fallback: draftOrderCreate + draftOrderComplete

Development/trial stores: orderCreate is limited to ~5 new orders per minute;
  this script sleeps between successful orderCreate calls to respect that.
"""

import os
import sys
import json
import time
import requests
from dotenv import load_dotenv

load_dotenv()

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")
SHOP = os.getenv("SHOP")  # e.g. test-upwork-store

if not all([CLIENT_ID, CLIENT_SECRET, SHOP]):
    sys.exit("Missing CLIENT_ID, CLIENT_SECRET or SHOP in .env")

SHOP_DOMAIN = f"{SHOP}.myshopify.com"
API_VERSION = "2026-01"
GRAPHQL_URL = f"https://{SHOP_DOMAIN}/admin/api/{API_VERSION}/graphql.json"


# ---------------------------------------------------------------------------
# Auth — client credentials grant (tokens expire after 24h)
# ---------------------------------------------------------------------------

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
    print("✓ Got access token")
    return token


# ---------------------------------------------------------------------------
# GraphQL helper
# ---------------------------------------------------------------------------

def gql(token: str, query: str, variables: dict = None) -> dict:
    headers = {
        "Content-Type": "application/json",
        "X-Shopify-Access-Token": token,
    }
    payload = {"query": query}
    if variables:
        payload["variables"] = variables

    resp = requests.post(GRAPHQL_URL, json=payload, headers=headers)
    resp.raise_for_status()
    data = resp.json()

    if "errors" in data:
        raise RuntimeError(
            f"GraphQL errors: {json.dumps(data['errors'], indent=2)}")

    return data


# ---------------------------------------------------------------------------
# Mutations
# ---------------------------------------------------------------------------

# Step 1: Create the product — Shopify auto-creates a default variant
CREATE_PRODUCT = """
mutation productCreate($product: ProductCreateInput!) {
  productCreate(product: $product) {
    product {
      id
      title
      variants(first: 1) {
        nodes {
          id
        }
      }
    }
    userErrors {
      field
      message
    }
  }
}
"""

# Step 2: Set price + SKU on the default variant (SKU is InventoryItemInput, not top-level)
UPDATE_VARIANT = """
mutation productVariantsBulkUpdate(
  $productId: ID!,
  $variants: [ProductVariantsBulkInput!]!
) {
  productVariantsBulkUpdate(productId: $productId, variants: $variants) {
    productVariants {
      id
      sku
      price
    }
    userErrors {
      field
      message
    }
  }
}
"""


def create_product(token: str, title: str, sku: str, price: str) -> dict:
    """
    Creates a product with SKU and price: productCreate, then
    productVariantsBulkUpdate (price + inventoryItem.sku).
    """
    data = gql(token, CREATE_PRODUCT, {"product": {
               "title": title, "status": "ACTIVE"}})
    errors = data["data"]["productCreate"]["userErrors"]
    if errors:
        raise RuntimeError(f"Error creating product '{title}': {errors}")

    product = data["data"]["productCreate"]["product"]
    product_id = product["id"]
    variant_id = product["variants"]["nodes"][0]["id"]

    update_data = gql(token, UPDATE_VARIANT, {
        "productId": product_id,
        "variants": [{
            "id": variant_id,
            "price": price,
            "inventoryItem": {"sku": sku},
        }],
    })
    update_errors = update_data["data"]["productVariantsBulkUpdate"]["userErrors"]
    if update_errors:
        raise RuntimeError(
            f"Error updating variant for '{title}': {update_errors}")

    print(
        f"  ✓ Product '{title}' (SKU: {sku}, price: {price}) — variant: {variant_id}")
    return {"product_id": product_id, "variant_id": variant_id, "sku": sku}


# ---------------------------------------------------------------------------
# Orders — orderCreate (write_orders) with draft-order fallback (write_draft_orders)
# ---------------------------------------------------------------------------

# Dev/trial stores: max ~5 orderCreate calls per minute.
_ORDER_CREATE_INTERVAL_SEC = 13

ORDER_CREATE = """
mutation orderCreate($order: OrderCreateOrderInput!, $options: OrderCreateOptionsInput) {
  orderCreate(order: $order, options: $options) {
    order {
      id
      name
    }
    userErrors {
      field
      message
    }
  }
}
"""

CREATE_DRAFT_ORDER = """
mutation draftOrderCreate($input: DraftOrderInput!) {
  draftOrderCreate(input: $input) {
    draftOrder {
      id
      name
    }
    userErrors {
      field
      message
    }
  }
}
"""

COMPLETE_DRAFT_ORDER = """
mutation draftOrderComplete($id: ID!) {
  draftOrderComplete(id: $id) {
    draftOrder {
      id
      order {
        id
        name
      }
    }
    userErrors {
      field
      message
    }
  }
}
"""


def _graphql_access_denied_for_field(err: RuntimeError, field: str) -> bool:
    s = str(err)
    return "ACCESS_DENIED" in s and field in s


def _create_order_via_draft(token: str, label: str, line_items: list) -> str:
    variables = {
        "input": {
            "lineItems": line_items,
            "email": "seed-test@example.com",
        }
    }
    data = gql(token, CREATE_DRAFT_ORDER, variables)
    errors = data["data"]["draftOrderCreate"]["userErrors"]
    if errors:
        raise RuntimeError(f"Error creating draft order '{label}': {errors}")

    draft_id = data["data"]["draftOrderCreate"]["draftOrder"]["id"]

    complete_data = gql(token, COMPLETE_DRAFT_ORDER, {"id": draft_id})
    complete_errors = complete_data["data"]["draftOrderComplete"]["userErrors"]
    if complete_errors:
        raise RuntimeError(
            f"Error completing draft order '{label}': {complete_errors}")

    order = complete_data["data"]["draftOrderComplete"]["draftOrder"]["order"]
    print(f"  ✓ Order '{label}' → {order['name']} (ID: {order['id']}) [draft]")
    return order["id"]


def create_order(token: str, label: str, line_items: list) -> str:
    """
    Creates a real order. Tries orderCreate first (needs write_orders);
    if Shopify returns ACCESS_DENIED for orderCreate, falls back to
    draftOrderCreate + draftOrderComplete (needs write_draft_orders).

    line_items: list of {"variantId": gid, "quantity": int}
    """
    order_vars = {
        "order": {
            "lineItems": line_items,
            "email": "seed-test@example.com",
            "note": label,
            "test": True,
            "financialStatus": "PAID",
        }
    }
    try:
        data = gql(token, ORDER_CREATE, order_vars)
    except RuntimeError as e:
        if _graphql_access_denied_for_field(e, "orderCreate"):
            return _create_order_via_draft(token, label, line_items)
        raise

    payload = data["data"]["orderCreate"]
    uerr = payload["userErrors"]
    if uerr:
        raise RuntimeError(f"Error creating order '{label}': {uerr}")

    order = payload["order"]
    if not order:
        raise RuntimeError(f"orderCreate returned no order for '{label}'")

    print(f"  ✓ Order '{label}' → {order['name']} (ID: {order['id']})")
    time.sleep(_ORDER_CREATE_INTERVAL_SEC)
    return order["id"]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print(f"\n=== Seeding store: {SHOP_DOMAIN} ===\n")

    token = get_access_token()

    # --- Create products ---
    print("\n[1/2] Creating products...")

    eu1 = create_product(token, "EU Widget",
                         sku="EU-WIDGET-01", price="29.99")
    eu2 = create_product(token, "EU Gadget",
                         sku="EU-GADGET-02", price="49.99")
    eu3 = create_product(token, "EU Part",
                         sku="EU-PART-03",   price="14.99")
    us1 = create_product(token, "US Widget",
                         sku="US-WIDGET-01", price="19.99")
    us2 = create_product(token, "US Gadget",
                         sku="US-GADGET-02", price="39.99")
    us3 = create_product(token, "US Part",
                         sku="US-PART-03",   price="9.99")
    unk1 = create_product(token, "Generic Widget",
                          sku="UNKNOWN-001",  price="9.99")
    unk2 = create_product(token, "Generic Part",
                          sku="UNKNOWN-002",  price="4.99")

    # --- Create 10 orders ---
    print("\n[2/2] Creating 10 orders...")

    # 1. EU only — single item
    create_order(token, "1. EU only (single item)", [
        {"variantId": eu1["variant_id"], "quantity": 1},
    ])

    # 2. EU only — multiple EU SKUs
    create_order(token, "2. EU only (multiple items)", [
        {"variantId": eu1["variant_id"], "quantity": 2},
        {"variantId": eu2["variant_id"], "quantity": 1},
        {"variantId": eu3["variant_id"], "quantity": 3},
    ])

    # 3. US only — single item
    create_order(token, "3. US only (single item)", [
        {"variantId": us1["variant_id"], "quantity": 1},
    ])

    # 4. US only — multiple US SKUs
    create_order(token, "4. US only (multiple items)", [
        {"variantId": us1["variant_id"], "quantity": 2},
        {"variantId": us2["variant_id"], "quantity": 1},
        {"variantId": us3["variant_id"], "quantity": 4},
    ])

    # 5. Mixed EU + US → unrouted (both regions present)
    create_order(token, "5. Mixed EU+US (unrouted — EU+US)", [
        {"variantId": eu1["variant_id"], "quantity": 1},
        {"variantId": us1["variant_id"], "quantity": 1},
    ])

    # 6. Mixed EU + US + Unknown → unrouted (EU+US still ambiguous)
    create_order(token, "6. Mixed EU+US+Unknown (unrouted — EU+US)", [
        {"variantId": eu2["variant_id"], "quantity": 1},
        {"variantId": us2["variant_id"], "quantity": 2},
        {"variantId": unk1["variant_id"], "quantity": 1},
    ])

    # 7. US- SKUs + unknown SKUs → US warehouse (no EU- on order; router ignores non-prefix SKUs)
    create_order(token, "7. US+Unknown (US takes priority)", [
        {"variantId": us3["variant_id"], "quantity": 2},
        {"variantId": unk2["variant_id"], "quantity": 1},
    ])

    # 8. Unknown SKUs only → UNROUTED (no SKU starts with EU- or US-)
    create_order(token, "8. Unknown only (edge case)", [
        {"variantId": unk1["variant_id"], "quantity": 2},
        {"variantId": unk2["variant_id"], "quantity": 2},
    ])

    # 9. Large EU order — high quantities
    create_order(token, "9. Large EU order (high quantities)", [
        {"variantId": eu1["variant_id"], "quantity": 10},
        {"variantId": eu2["variant_id"], "quantity": 5},
        {"variantId": eu3["variant_id"], "quantity": 8},
    ])

    # 10. Large mixed order — EU + US + unknown (unrouted: EU- and US- both present)
    create_order(token, "10. Large mixed order (all SKU types)", [
        {"variantId": eu1["variant_id"], "quantity": 3},
        {"variantId": eu3["variant_id"], "quantity": 2},
        {"variantId": us2["variant_id"], "quantity": 4},
        {"variantId": us3["variant_id"], "quantity": 1},
        {"variantId": unk1["variant_id"], "quantity": 2},
    ])

    print("\n=== Seed complete ✓ ===")
    print("Verify your data at:")
    print(f"  https://{SHOP_DOMAIN}/admin/products")
    print(f"  https://{SHOP_DOMAIN}/admin/orders\n")


if __name__ == "__main__":
    main()
