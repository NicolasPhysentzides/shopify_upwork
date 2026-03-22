"""
DCL REST API (US warehouse path).

Docs referenced:
  - Overview (auth, base URL, batches): https://api.dclcorp.com/
  - POST api/v1/batches (sample JSON body): https://api.dclcorp.com/Help/Api/POST-api-v1-batches

Authentication: HTTP Basic over SSL (RFC 2617) per DCL introduction.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import requests

logger = logging.getLogger(__name__)

DCL_BASE = os.getenv("DCL_API_BASE", "https://api.dclcorp.com/api/v1")


class DclClient:
    """Submit order batches to DCL (documented batch + order + lines shape)."""

    def __init__(
        self,
        username: str | None = None,
        password: str | None = None,
        account_number: str | None = None,
        *,
        base_url: str = DCL_BASE,
    ) -> None:
        self._user = (username or os.getenv("DCL_API_USER") or "").strip()
        self._password = (password or os.getenv(
            "DCL_API_PASSWORD") or "").strip()
        self._account = (account_number or os.getenv(
            "DCL_ACCOUNT_NUMBER") or "").strip()
        self._base = base_url.rstrip("/")

    @property
    def batches_url(self) -> str:
        return f"{self._base}/batches"

    def _basic_auth(self) -> tuple[str, str]:
        if not self._user or not self._password:
            raise ValueError(
                "DCL_API_USER and DCL_API_PASSWORD are required for live DCL calls")
        return (self._user, self._password)

    def build_batch_payload(
        self,
        *,
        order_number: str,
        lines: list[dict[str, Any]],
        shipping_address: dict[str, Any],
        account_number: str | None = None,
        ordered_date: str | None = None,
        shipping_carrier: str = "FEDEX",
        shipping_service: str = "GROUND",
        allow_partial: bool = True,
    ) -> dict[str, Any]:
        """
        Top-level batch object per POST-api-v1/batches sample:
        allow_partial, optional location, orders[] with order_number, account_number,
        shipping_address, lines[] (line_number, item_number, description, quantity).
        """
        acct = (account_number if account_number is not None else self._account).strip()
        if not acct:
            raise ValueError(
                "DCL account_number: set DCL_ACCOUNT_NUMBER or pass account_number= "
                "(see DCL batch sample on POST-api-v1-batches)"
            )
        return {
            "allow_partial": allow_partial,
            "orders": [
                {
                    "order_number": order_number,
                    "account_number": acct,
                    "ordered_date": ordered_date or "1970-01-01",
                    "shipping_carrier": shipping_carrier,
                    "shipping_service": shipping_service,
                    "shipping_address": shipping_address,
                    "lines": lines,
                }
            ],
        }

    def post_batches(
        self,
        body: dict[str, Any],
        *,
        dry_run: bool,
    ) -> requests.Response | None:
        if dry_run:
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Basic ***",
            }
            _log_intended_request("POST", self.batches_url, headers, body)
            return None

        r = requests.post(
            self.batches_url,
            json=body,
            auth=self._basic_auth(),
            headers={"Content-Type": "application/json"},
            timeout=120,
        )
        return r


def _log_intended_request(
    method: str,
    url: str,
    headers: dict[str, str],
    body: Any,
) -> None:
    logger.info("[dry_run] Intended HTTP request:\n%s", json.dumps(
        {"method": method, "url": url, "headers": headers, "json_body": body},
        indent=2,
    ))
    print(json.dumps(
        {"method": method, "url": url, "headers": headers, "json_body": body},
        indent=2,
    ))
