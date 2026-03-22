"""
SKU-prefix warehouse routing (standalone module).

Takes a flat list of SKU strings for one logical order/shipment; returns EU, US, or UNROUTED.
No dependency on Shopify or any fetch script — callers supply the SKU list.
CLI smoke test: python warehouse_router_check.py

Rules (whole order — route_warehouse):
  - Any SKU starting with 'EU-' and any with 'US-' -> UNROUTED (ambiguous)
  - Any SKU that is neither 'EU-' nor 'US-' prefixed -> UNROUTED if the order also has
    any EU- or US- SKU (cannot ship a partial mystery line to one 3PL)
  - Else if every SKU starts with 'EU-' -> EU (ShipBob)
  - Else if every SKU starts with 'US-' -> US (DCL)
  - Otherwise -> UNROUTED (no EU-/US- prefix on any line, or empty)

Per product (single SKU — route_product_sku): EU- -> EU, US- -> US, else UNROUTED.
"""

from __future__ import annotations

from enum import Enum


class Warehouse(str, Enum):
    EU = "EU"  # ShipBob
    US = "US"  # DCL
    UNROUTED = "UNROUTED"


def route_warehouse(skus: list[str]) -> Warehouse:
    """
    Decide warehouse from a list of SKUs (one shipment / one business order -> one warehouse).

    Ordered rules:
    1) If any SKU starts with 'EU-' AND any with 'US-' -> UNROUTED (ambiguous).
    2) If any SKU lacks both 'EU-' and 'US-' prefixes while another SKU has EU- or US- ->
       UNROUTED (mixed routable + unroutable lines).
    3) Else if every non-empty SKU starts with 'EU-' -> EU.
    4) Else if every non-empty SKU starts with 'US-' -> US.
    5) Else -> UNROUTED (e.g. only UNKNOWN- style SKUs, or empty).

    Edge cases (UNROUTED):
    - Mixed EU- and US- on one order; or routable + unroutable SKUs together.
    - No SKUs; or no line has an EU-/US- prefix.
    """
    normalized = [s.strip() for s in skus if s and str(s).strip()]
    if not normalized:
        return Warehouse.UNROUTED

    def is_region_prefixed(s: str) -> bool:
        return s.startswith("EU-") or s.startswith("US-")

    has_eu = any(s.startswith("EU-") for s in normalized)
    has_us = any(s.startswith("US-") for s in normalized)
    if has_eu and has_us:
        return Warehouse.UNROUTED
    if (has_eu or has_us) and any(not is_region_prefixed(s) for s in normalized):
        return Warehouse.UNROUTED
    if has_eu and all(s.startswith("EU-") for s in normalized):
        return Warehouse.EU
    if has_us and all(s.startswith("US-") for s in normalized):
        return Warehouse.US
    return Warehouse.UNROUTED


def route_product_sku(sku: str | None) -> Warehouse:
    """
    Where one product line would go, using only that SKU's prefix (sibling lines ignored).

    EU- -> EU, US- -> US, empty/whitespace/unknown prefix -> UNROUTED.
    For a full shipment decision on a multi-line order, use route_warehouse(all_skus).
    """
    if sku is None:
        return Warehouse.UNROUTED
    s = sku.strip()
    if not s:
        return Warehouse.UNROUTED
    return route_warehouse([s])
