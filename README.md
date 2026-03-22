# Shopify → warehouse routing (technical exercise)

Small Python integration: pull a **bounded** set of recent orders from Shopify (Admin GraphQL), apply SKU-prefix rules, and build or log the outbound JSON for **ShipBob** (EU) or **DCL** (US) using shapes from their public API docs.

## Setup

- Python 3.10+ recommended.
- `pip install -r requirements.txt`
- Copy `.env.example` to `.env` and set `CLIENT_ID`, `CLIENT_SECRET`, `SHOP` (store subdomain or URL variants are normalized in code). For live warehouse calls, add the env vars referenced in `shipbob_client.py` / `dcl_client.py`.

## What to run

| Script | Purpose |
|--------|---------|
| `shopify_api.py` | Smoke test: client-credentials token + a minimal GraphQL ping. |
| `create_sample_data.py` / `delete_sample_data.py` | Optional: seed or tear down test products/orders in a dev store. |
| `shopify_fetch_and_route_subset.py` | Fetch recent orders (capped, paginated), print each order’s routed warehouse. `-n` or `SHOPIFY_MAX_ORDERS` limits count. |
| `warehouse_router_check.py` | Exercise routing rules and edge cases without calling Shopify (built-in examples or CLI SKU lists; optional Excel-style report). |
| `warehouse_payload_send_or_log.py` | Same fetch + route, then **log** (default) or **send** the warehouse request. Doc links for each vendor are in the file header. |

Module layout (no web framework on purpose):

- **`shopify_orders.py`** — OAuth client-credentials, `execute_graphql`, `orders` / `order` queries, and small dataclasses (`OrderRow`, line items, address) so the rest of the code does not parse raw JSON everywhere.
- **`warehouse_router.py`** — Pure routing from a list of SKUs. No Shopify, no HTTP. Easy to unit test and reuse from a worker or a different trigger later.
- **`warehouse_payload_from_order.py`** — Maps `OrderRow` into ShipBob / DCL field names and nesting per their docs.
- **`shipbob_client.py` / `dcl_client.py`** — Thin `requests` wrappers for the documented endpoints and auth styles (Bearer + channel header vs Basic).

---

## Why the code is split this way

The task asked for GraphQL usage, clear routing, separate classes per external API, and **not** a pile of accidental abstractions. So the split is basically: *fetch and normalize once*, *decide warehouse in one place*, *translate to each 3PL’s JSON in another*, *call HTTP in thin clients*.

Keeping **`warehouse_router.py` free of Shopify** mattered because the rules are the bit that will change in real life (new regions, split shipments, overrides). You should not have to re-read GraphQL response shapes to reason about “does this order go to EU or US?”.

Long doc URLs and query names live in **file-level comments** next to the code that uses them. That was a deliberate tradeoff: a bit noisy in source, but reviewers can see *which* doc page matched *which* request without hunting through a separate design doc.

---

## How I’d scale this in production

**Ingest:** I would not rely on a cron that re-queries “last 30 days” as the primary path. I’d use **Shopify webhooks** (`orders/create`, `orders/updated`, cancellations) into a queue, with polling as a backfill or reconciliation job. That cuts API load and avoids missing orders if the window is wrong.

**Processing:** A small **worker** (or Lambda-style function) that consumes queue messages, loads idempotent state (“already sent to 3PL for this fulfillment”), runs the same routing + payload mapping, and posts to ShipBob/DCL. Retries with backoff, **dead-letter** queue for `UNROUTED` or vendor errors, and alerts when a vendor’s schema drifts.

**Data model:** Persist enough to retry safely: Shopify order/fulfillment IDs, chosen warehouse, request payload hash, vendor response id, last error. **Idempotency keys** on outbound calls where the vendor supports them.

**Rules:** Today routing is prefix rules on SKUs for one shipment. Production usually needs **product master data** (SKU → warehouse, hazmat, carrier constraints), **split fulfillments** when lines go to different nodes, and **manual review** paths for ambiguous orders instead of silently dropping them.

**Observability:** Structured logs, metrics (routed vs unrouted, latency per vendor, error rate), and tracing across Shopify → router → 3PL.

---

## Tradeoffs and assumptions

- **Routing vs task wording:** The brief says “if any SKU is EU- route EU, else if any is US- route US.” I treated **mixed EU- and US- on the same order** as **unrouted**—you cannot honestly send one consolidated shipment to two 3PLs. Same for **EU-/US- lines mixed with SKUs that have no region prefix**: I mark those **unrouted** rather than shipping “part of the order” to one warehouse and leaving the rest undefined.
- **Auth:** Shopify uses the **client credentials** flow for custom apps in this repo; your production app might use OAuth per merchant—same GraphQL, different token lifecycle.
- **Warehouse calls:** Default path is **log / simulate** so you can review JSON without credentials. Live POSTs need real tokens and correct channel/account fields; ShipBob in particular needs a **channel id** from the GET channels call before create order works.
- **Scope:** No DB, no DI framework, no async—intentionally small. Pagination is handled for orders and line items to a configurable cap, not an infinite crawl.
- **Sample data:** The seed scripts are helpers for a dev store; they are not required for the core flow.

If something in the vendor docs was ambiguous (field optional vs required, exact string enums), I biased toward **matching the documented sample JSON** and leaving a short comment in code where I had to guess.
