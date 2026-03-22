"""Shopify Admin GraphQL: auth, execute_graphql, bounded recent orders (fetch + routing scripts)."""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

load_dotenv()

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")
SHOP = os.getenv("SHOP")


def normalize_shop_subdomain(raw: str | None) -> str:
    """
    SHOP in .env may be:
      - subdomain only (e.g. test-upwork-store)
      - https://test-upwork-store.myshopify.com
      - https://admin.shopify.com/store/test-upwork-store

    Admin API calls use https://{subdomain}.myshopify.com/... (subdomain matches store handle).
    """
    s = (raw or "").strip().rstrip("/")
    if not s:
        return ""
    if s.lower().startswith(("http://", "https://")):
        parsed = urlparse(s)
        host = (parsed.hostname or "").lower()
        if host == "admin.shopify.com":
            parts = [p for p in parsed.path.strip("/").split("/") if p]
            if len(parts) >= 2 and parts[0].lower() == "store":
                return parts[1].strip()
            return ""
        s = parsed.hostname or ""
    if s.lower().endswith(".myshopify.com"):
        s = s[: -len(".myshopify.com")].rstrip(".")
    return s.strip()

API_VERSION = "2026-01"
_HTTP_TIMEOUT = (15.0, 60.0)


@dataclass
class LineItemRow:
    sku: str | None
    variant_sku: str | None
    quantity: int
    title: str | None = None

    def skus_for_routing(self) -> list[str]:
        out: list[str] = []
        if self.sku and self.sku.strip():
            out.append(self.sku.strip())
        vs = (self.variant_sku or "").strip()
        if vs and vs not in out:
            out.append(vs)
        return out


@dataclass
class ShippingAddressRow:
    name: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    company: str | None = None
    address1: str | None = None
    address2: str | None = None
    city: str | None = None
    province_code: str | None = None
    country_code: str | None = None
    zip_code: str | None = None
    phone: str | None = None


@dataclass
class OrderRow:
    id: str
    name: str
    created_at: str
    email: str | None = None
    shipping_address: ShippingAddressRow | None = None
    line_items: list[LineItemRow] = field(default_factory=list)


ORDERS_QUERY = """
query RecentOrders($first: Int!, $query: String!, $after: String, $lineItemsFirst: Int!) {
  orders(first: $first, query: $query, after: $after, sortKey: CREATED_AT, reverse: true) {
    pageInfo {
      hasNextPage
      endCursor
    }
    edges {
      node {
        id
        name
        createdAt
        email
        shippingAddress {
          name
          firstName
          lastName
          company
          address1
          address2
          city
          provinceCode
          zip
          phone
          countryCodeV2
        }
        lineItems(first: $lineItemsFirst) {
          pageInfo {
            hasNextPage
            endCursor
          }
          nodes {
            title
            quantity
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

ORDER_LINE_ITEMS_QUERY = """
query OrderLineItems($id: ID!, $first: Int!, $after: String) {
  order(id: $id) {
    lineItems(first: $first, after: $after) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        title
        quantity
        sku
        variant {
          sku
        }
      }
    }
  }
}
"""


class ShopifyGraphQLClient:
    def __init__(
        self,
        shop: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        api_version: str = API_VERSION,
    ) -> None:
        self.shop = normalize_shop_subdomain(shop or SHOP or "")
        self.client_id = client_id or CLIENT_ID
        self.client_secret = client_secret or CLIENT_SECRET
        self.api_version = api_version
        if not self.shop:
            raise ValueError(
                "SHOP is required (subdomain only, e.g. my-store, not the full URL)"
            )
        if not self.client_id or not self.client_secret:
            raise ValueError("CLIENT_ID and CLIENT_SECRET are required")

        self._shop_domain = f"{self.shop}.myshopify.com"
        self._graphql_url = (
            f"https://{self._shop_domain}/admin/api/{self.api_version}/graphql.json"
        )
        self._token_url = f"https://{self._shop_domain}/admin/oauth/access_token"

    def get_access_token(self) -> str:
        resp = requests.post(
            self._token_url,
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            timeout=_HTTP_TIMEOUT,
        )
        if resp.status_code == 404:
            raise RuntimeError(
                f"Shopify returned 404 for {self._token_url}. "
                "That usually means the shop subdomain is wrong or the store no longer exists. "
                "In .env set SHOP to the subdomain only (e.g. testing-upwork-store), matching "
                "your store URL https://<subdomain>.myshopify.com. "
                "Use the same store where the custom app (CLIENT_ID / CLIENT_SECRET) is installed."
            ) from None
        resp.raise_for_status()
        body = resp.json()
        token = body.get("access_token")
        if not token:
            raise RuntimeError(f"No access_token in OAuth response: {body}")
        return token

    @staticmethod
    def _line_item_rows_from_nodes(nodes: list) -> list[LineItemRow]:
        line_items: list[LineItemRow] = []
        for li in nodes:
            qty = li.get("quantity")
            try:
                q = int(qty) if qty is not None else 0
            except (TypeError, ValueError):
                q = 0
            variant = li.get("variant") or {}
            line_items.append(
                LineItemRow(
                    sku=li.get("sku"),
                    variant_sku=variant.get("sku"),
                    quantity=q,
                    title=li.get("title"),
                )
            )
        return line_items

    def _fetch_remaining_line_items(
        self,
        token: str,
        order_id: str,
        *,
        after: str,
        page_size: int,
    ) -> list[LineItemRow]:
        out: list[LineItemRow] = []
        cursor: str | None = after
        while cursor:
            data = self.execute_graphql(
                token,
                ORDER_LINE_ITEMS_QUERY,
                {
                    "id": order_id,
                    "first": page_size,
                    "after": cursor,
                },
            )
            order_node = (data.get("data") or {}).get("order")
            if not order_node:
                break
            conn = order_node.get("lineItems") or {}
            nodes = conn.get("nodes") or []
            out.extend(self._line_item_rows_from_nodes(nodes))
            page_info = conn.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
            if not cursor:
                break
        return out

    def execute_graphql(
        self, token: str, query: str, variables: dict | None = None
    ) -> dict:
        payload: dict = {"query": query}
        if variables is not None:
            payload["variables"] = variables
        resp = requests.post(
            self._graphql_url,
            json=payload,
            headers={
                "Content-Type": "application/json",
                "X-Shopify-Access-Token": token,
            },
            timeout=_HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("errors"):
            raise RuntimeError(
                "GraphQL errors:\n" + json.dumps(data["errors"], indent=2)
            )
        return data

    def fetch_recent_orders(
        self,
        *,
        token: str | None = None,
        days_back: int = 30,
        page_size: int = 25,
        max_orders: int = 100,
        line_items_first: int = 50,
    ) -> list[OrderRow]:
        """Recent orders (created_at filter, cursor pagination, max_orders cap); all line items per order."""
        if page_size < 1 or page_size > 250:
            raise ValueError("page_size must be between 1 and 250")
        if max_orders < 1:
            raise ValueError("max_orders must be at least 1")
        if line_items_first < 1 or line_items_first > 250:
            raise ValueError("line_items_first must be between 1 and 250")

        t = token or self.get_access_token()
        since = (datetime.now(timezone.utc) - timedelta(days=days_back)).date()
        search_query = f"created_at:>='{since.isoformat()}T00:00:00Z'"

        orders: list[OrderRow] = []
        cursor: str | None = None

        while len(orders) < max_orders:
            first = min(page_size, max_orders - len(orders))
            variables = {
                "first": first,
                "query": search_query,
                "after": cursor,
                "lineItemsFirst": line_items_first,
            }
            data = self.execute_graphql(t, ORDERS_QUERY, variables)
            conn = (data.get("data") or {}).get("orders") or {}
            page_info = conn.get("pageInfo") or {}
            edges = conn.get("edges") or []

            for edge in edges:
                node = edge.get("node") or {}
                li_conn = node.get("lineItems") or {}
                li_nodes = li_conn.get("nodes") or []
                li_page = li_conn.get("pageInfo") or {}
                line_items = self._line_item_rows_from_nodes(li_nodes)
                if li_page.get("hasNextPage"):
                    end = li_page.get("endCursor")
                    if end:
                        oid = str(node.get("id", ""))
                        line_items.extend(
                            self._fetch_remaining_line_items(
                                t,
                                oid,
                                after=end,
                                page_size=line_items_first,
                            )
                        )
                sa = node.get("shippingAddress")
                shipping: ShippingAddressRow | None = None
                if isinstance(sa, dict) and sa:
                    shipping = ShippingAddressRow(
                        name=sa.get("name"),
                        first_name=sa.get("firstName"),
                        last_name=sa.get("lastName"),
                        company=sa.get("company"),
                        address1=sa.get("address1"),
                        address2=sa.get("address2"),
                        city=sa.get("city"),
                        province_code=sa.get("provinceCode"),
                        country_code=sa.get("countryCodeV2"),
                        zip_code=sa.get("zip"),
                        phone=sa.get("phone"),
                    )
                orders.append(
                    OrderRow(
                        id=str(node.get("id", "")),
                        name=str(node.get("name", "")),
                        created_at=str(node.get("createdAt", "")),
                        email=node.get("email"),
                        shipping_address=shipping,
                        line_items=line_items,
                    )
                )
                if len(orders) >= max_orders:
                    break

            if len(orders) >= max_orders:
                break
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
            if not cursor:
                break

        return orders
