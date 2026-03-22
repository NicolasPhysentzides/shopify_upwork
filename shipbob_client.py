"""
ShipBob Public API (EU warehouse path).

Docs referenced:
  - Get channels: https://developer.shipbob.com/api/channels/get-channels
    GET https://api.shipbob.com/2026-01/channel
  - Create order: https://developer.shipbob.com/api/orders/create-order
    POST https://api.shipbob.com/2026-01/order
    Headers: Authorization: Bearer <token>, shipbob_channel_id: <id from get channels>
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import requests

logger = logging.getLogger(__name__)

# Fixed to match ShipBob docs (get-channels / create-order examples).
_SHIPBOB_BASE_URL = "https://api.shipbob.com"
_SHIPBOB_API_VERSION = "2026-01"


class ShipBobClient:
    """Wrapper for ShipBob channel list + order create (documented JSON shapes)."""

    def __init__(
        self,
        access_token: str | None = None,
        channel_id: str | None = None,
    ) -> None:
        self._token = (access_token or os.getenv(
            "SHIPBOB_ACCESS_TOKEN") or "").strip()
        self._channel_id = (channel_id or os.getenv(
            "SHIPBOB_CHANNEL_ID") or "").strip()
        self._base = _SHIPBOB_BASE_URL.rstrip("/")
        self._version = _SHIPBOB_API_VERSION

    @property
    def channel_url(self) -> str:
        return f"{self._base}/{self._version}/channel"

    @property
    def order_url(self) -> str:
        return f"{self._base}/{self._version}/order"

    def _auth_headers(self, *, for_live: bool) -> dict[str, str]:
        if for_live:
            if not self._token:
                raise ValueError(
                    "SHIPBOB_ACCESS_TOKEN is required for live ShipBob calls")
            return {"Authorization": f"Bearer {self._token}"}
        auth = f"Bearer {self._token}" if self._token else "Bearer <set SHIPBOB_ACCESS_TOKEN for live>"
        return {"Authorization": auth}

    def get_channels(
        self,
        *,
        records_per_page: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """GET /{version}/channel — list channels (pagination via query params per docs)."""
        params: dict[str, str] = {}
        if records_per_page is not None:
            params["RecordsPerPage"] = str(records_per_page)
        if cursor:
            params["Cursor"] = cursor
        r = requests.get(
            self.channel_url,
            headers=self._auth_headers(for_live=True),
            params=params or None,
            timeout=60,
        )
        r.raise_for_status()
        return r.json()

    def build_create_order_payload(
        self,
        *,
        shopify_order_name: str,
        shopify_order_id: str,
        line_items: list[dict[str, Any]],
        recipient: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Body schema: Orders.CreateOrderModel (OpenAPI on create-order page).
        Required top-level: reference_id, recipient, products, shipping_method, type.
        Each product by reference_id: name, quantity, reference_id.
        """
        products: list[dict[str, Any]] = []
        for i, row in enumerate(line_items, start=1):
            sku = (row.get("reference_id") or "").strip()
            name = (row.get("name") or sku or f"Line {i}").strip()
            qty = int(row.get("quantity") or 0)
            if qty < 1:
                continue
            products.append(
                {
                    "reference_id": sku,
                    "name": name,
                    "quantity": qty,
                }
            )
        return {
            "reference_id": shopify_order_id,
            "order_number": shopify_order_name,
            "type": "DTC",
            "sales_channel": "shopify",
            "shipping_method": "Standard",
            "products": products,
            "recipient": recipient,
        }

    def create_order(
        self,
        body: dict[str, Any],
        *,
        dry_run: bool,
    ) -> requests.Response | None:
        """
        POST create order. Requires shipbob_channel_id header per ShipBob docs.
        """
        headers = {
            **self._auth_headers(for_live=not dry_run),
            "Content-Type": "application/json",
        }
        ch = self._channel_id or "<set SHIPBOB_CHANNEL_ID from GET /2026-01/channel>"
        headers["shipbob_channel_id"] = self._channel_id if self._channel_id else ch

        if dry_run:
            _log_intended_request("POST", self.order_url, headers, body)
            return None

        if not self._channel_id:
            raise ValueError(
                "SHIPBOB_CHANNEL_ID is required (from GET channel — see get-channels doc)"
            )

        r = requests.post(
            self.order_url,
            headers={
                **self._auth_headers(for_live=True),
                "Content-Type": "application/json",
                "shipbob_channel_id": self._channel_id,
            },
            json=body,
            timeout=120,
        )
        return r


def _redact_headers(h: dict[str, str]) -> dict[str, str]:
    out = dict(h)
    auth = out.get("Authorization", "")
    if auth.startswith("Bearer ") and len(auth) > 20:
        out["Authorization"] = "Bearer ***"
    return out


def _log_intended_request(
    method: str,
    url: str,
    headers: dict[str, str],
    body: Any,
) -> None:
    """Simulate: log the exact request that would be sent (secrets redacted)."""
    log_payload = {
        "method": method,
        "url": url,
        "headers": _redact_headers(headers),
        "json_body": body,
    }
    logger.info("[dry_run] Intended HTTP request:\n%s",
                json.dumps(log_payload, indent=2))
    print(json.dumps(log_payload, indent=2))
