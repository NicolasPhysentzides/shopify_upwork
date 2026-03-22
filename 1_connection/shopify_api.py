"""Run from repo root: python 1_connection/shopify_api.py

Shopify docs: client-credentials (shopify.dev → client-credentials-grant), Admin GraphQL (shopify.dev → admin-graphql).
"""

from shopify_orders import normalize_shop_subdomain
import json
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))


load_dotenv()


def main() -> None:
    cid, sec, raw = os.getenv("CLIENT_ID"), os.getenv(
        "CLIENT_SECRET"), os.getenv("SHOP")
    if not cid or not sec or not raw:
        sys.exit("Missing CLIENT_ID, CLIENT_SECRET, or SHOP in .env")

    shop = normalize_shop_subdomain(raw)
    if not shop:
        sys.exit("Bad SHOP value in .env")

    host = f"{shop}.myshopify.com"
    token_url = f"https://{host}/admin/oauth/access_token"
    gql_url = f"https://{host}/admin/api/2026-01/graphql.json"

    try:
        t = requests.post(
            token_url,
            data={"grant_type": "client_credentials",
                  "client_id": cid, "client_secret": sec},
            timeout=30,
        )
        t.raise_for_status()
        token = t.json().get("access_token")
        if not token:
            sys.exit("No access_token in response")

        g = requests.post(
            gql_url,
            json={"query": "query { shop { name } }"},
            headers={"Content-Type": "application/json",
                     "X-Shopify-Access-Token": token},
            timeout=30,
        )
        g.raise_for_status()
        data = g.json()
    except requests.RequestException as e:
        sys.exit(str(e))

    if data.get("errors"):
        sys.exit(json.dumps(data["errors"]))

    name = ((data.get("data") or {}).get("shop") or {}).get("name")
    print("OK" + (f" ({name})" if name else ""))


if __name__ == "__main__":
    main()
