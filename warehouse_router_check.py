"""
Task step 3 — routing rules / edge cases (no Shopify; uses warehouse_router.py).

Check where each product (SKU) goes, and where the whole order goes.

Uses warehouse_router.route_product_sku (per line) and route_warehouse (entire order).
For each order, reports whether it is successful to be sent (routed to EU or US) or
problematic (UNROUTED, with a short reason). After each batch of orders, prints
descriptive statistics: counts, percentages, problematic breakdown by reason, and
which orders are problematic.

With --excel, writes a standard .xlsx (Office Open XML, no extra dependencies)
listing every problematic order, the issue, and recommended fixes.

No Shopify — pass SKUs yourself (e.g. from shopify_fetch_and_route_subset output).

Run:
  python warehouse_router_check.py
      → built-in examples: each product, then whole order.

  python warehouse_router_check.py -p EU-WIDGET-01 -p UNKNOWN-001
      → per-SKU routing only (repeat -p).

  python warehouse_router_check.py "#1001:EU-WIDGET-01,US-PART-01"
      → per product on the order, then combined order routing.

  python warehouse_router_check.py --excel
      → examples + default file warehouse_problematic_orders.xlsx

  python warehouse_router_check.py ORDER:skus --excel report.xlsx
      → your orders + Excel report.
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from warehouse_router import Warehouse, route_product_sku, route_warehouse


@dataclass(frozen=True)
class OrderAnalysis:
    order_label: str
    skus: list[str]
    warehouse: Warehouse
    outcome_label: str
    detail: str
    problem_code: str | None


def _warehouse_display(w: Warehouse) -> str:
    return "Unknown" if w == Warehouse.UNROUTED else w.value


def _order_send_outcome(
    skus: list[str], ow: Warehouse
) -> tuple[str, str, str | None]:
    """
    Classify the order for fulfillment: successful to be sent vs problematic.

    Returns (label, detail, problem_code). problem_code is None when successful;
    otherwise one of: no_skus, mixed_eu_us, mixed_routable_unroutable, no_eu_us_prefix.
    """
    if ow in (Warehouse.EU, Warehouse.US):
        return ("successful to be sent", f"warehouse {ow.value}", None)

    normalized = [s.strip() for s in skus if s and str(s).strip()]
    if not normalized:
        return ("problematic", "no SKUs — cannot route", "no_skus")

    has_eu = any(s.startswith("EU-") for s in normalized)
    has_us = any(s.startswith("US-") for s in normalized)

    def _region_prefixed(s: str) -> bool:
        return s.startswith("EU-") or s.startswith("US-")

    if has_eu and has_us:
        return (
            "problematic",
            "mixed EU- and US- lines — ambiguous",
            "mixed_eu_us",
        )

    if (has_eu or has_us) and any(not _region_prefixed(s) for s in normalized):
        return (
            "problematic",
            "EU-/US- lines mixed with SKUs that are not EU- or US-",
            "mixed_routable_unroutable",
        )

    return (
        "problematic",
        "no EU-/US- prefix on any line — manual review",
        "no_eu_us_prefix",
    )


_FIX_GUIDANCE: dict[str, str] = {
    "no_skus": (
        "Ensure the order has line items with SKUs in Shopify (or your OMS). "
        "Without SKUs, no warehouse can be chosen safely."
    ),
    "mixed_eu_us": (
        "Resolve region conflict: split into two shipments (EU lines vs US lines), "
        "remove or substitute lines so the order is single-region, or define an "
        "explicit split-shipment policy and fulfill from both warehouses."
    ),
    "no_eu_us_prefix": (
        "Align SKUs with routing rules: use EU- or US- prefixes on master SKUs, "
        "or add a mapping from internal/legacy SKUs to regional SKUs before routing."
    ),
    "mixed_routable_unroutable": (
        "Every line on the order must be EU- or US- for a single-warehouse send, "
        "or split/replace lines so unknown SKUs are resolved before routing."
    ),
}


def _fix_guidance(problem_code: str) -> str:
    return _FIX_GUIDANCE.get(
        problem_code,
        "Review routing rules and order data; classify manually.",
    )


def analyze_order(order_label: str, skus: list[str]) -> OrderAnalysis:
    ow = route_warehouse(skus)
    lab, det, code = _order_send_outcome(skus, ow)
    return OrderAnalysis(
        order_label=order_label,
        skus=list(skus),
        warehouse=ow,
        outcome_label=lab,
        detail=det,
        problem_code=code,
    )


def _per_line_routing_summary(skus: list[str]) -> str:
    if not skus:
        return "(none)"
    parts = []
    for s in skus:
        w = route_product_sku(s)
        parts.append(f"{s} -> {_warehouse_display(w)}")
    return "; ".join(parts)


def _print_order_verdict(
    label: str, detail: str, *, indent: str = "    "
) -> None:
    print(f"{indent}>>> order status: {label} — {detail}")


def _print_descriptive_statistics(
    analyses: list[OrderAnalysis],
    *,
    title: str = "Descriptive statistics (orders)",
) -> None:
    n = len(analyses)
    if n == 0:
        return
    ok = sum(1 for a in analyses if a.outcome_label == "successful to be sent")
    bad = n - ok
    print(f"{title}")
    print(f"  Total orders: {n}")
    print(f"  Successful to be sent: {ok} ({100.0 * ok / n:.1f}%)")
    print(f"  Problematic: {bad} ({100.0 * bad / n:.1f}%)")
    if bad == 0:
        print()
        return
    prob_rows = [
        (a.order_label, a.detail)
        for a in analyses
        if a.outcome_label == "problematic"
    ]
    by_reason = Counter(det for _, det in prob_rows)
    print("  Problematic — count by reason:")
    for reason, cnt in by_reason.most_common():
        pct_bad = 100.0 * cnt / bad
        print(f"    {cnt} ({pct_bad:.1f}% of problematic): {reason}")
    print("  Problematic — which orders:")
    for name, det in prob_rows:
        print(f"    {name}: {det}")
    print()


def _parse_order_spec(spec: str) -> tuple[str, list[str]] | None:
    if ":" not in spec:
        print(
            f"Skip invalid {spec!r} — use ORDER:sku1,sku2 "
            "(example: '#1001:EU-WIDGET-01')",
            file=sys.stderr,
        )
        return None
    name, rest = spec.split(":", 1)
    skus = [x.strip() for x in rest.split(",") if x.strip()]
    return (name.strip() or "(order)"), skus


def _col_letter(n: int) -> str:
    """1-based column index to Excel column letters (A, B, …, Z, AA, …)."""
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _sanitize_excel_sheet_name(name: str, fallback_idx: int) -> str:
    invalid = "[]:*?/\\"
    out = "".join("_" if c in invalid else c for c in name).strip() or f"Sheet{fallback_idx}"
    return out[:31]


def _xlsx_cell_text(s: str) -> str:
    """XML text for inlineStr <t> (line breaks as &#10;)."""
    cleaned = "".join(
        ch for ch in str(s) if ch in "\n\t" or ord(ch) >= 32
    )
    return escape(cleaned).replace("\n", "&#10;")


def _xlsx_attr_text(s: str) -> str:
    return escape(s, {'"': "&quot;", "'": "&apos;"})


def _worksheet_xml_from_rows(rows: list[list[str]]) -> str:
    if not rows:
        rows = [[""]]
    max_cols = max((len(r) for r in rows), default=1)
    if max_cols < 1:
        max_cols = 1
    padded: list[list[str]] = []
    for r in rows:
        rr = [str(x) if x is not None else "" for x in r]
        rr.extend([""] * (max_cols - len(rr)))
        padded.append(rr)
    nrows = len(padded)
    data_rows: list[str] = []
    for ri, row in enumerate(padded, start=1):
        cells: list[str] = []
        for ci, val in enumerate(row, start=1):
            ref = f"{_col_letter(ci)}{ri}"
            t = _xlsx_cell_text(val)
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{t}</t></is></c>')
        data_rows.append(f'<row r="{ri}">' + "".join(cells) + "</row>")
    ref = f"A1:{_col_letter(max_cols)}{nrows}"
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="{ref}"/>'
        "<sheetViews><sheetView workbookViewId=\"0\"/></sheetViews>"
        '<sheetFormatPr defaultRowHeight="15"/>'
        "<sheetData>"
        + "".join(data_rows)
        + "</sheetData></worksheet>"
    )


def _write_ooxml_xlsx(path: Path, sheets: list[tuple[str, list[list[str]]]]) -> None:
    """Write a minimal valid .xlsx (ZIP of OOXML parts) using the standard library."""
    if not sheets:
        raise ValueError("at least one sheet required")

    styles_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
 <fonts count="1"><font><sz val="11"/><color theme="1"/><name val="Calibri"/><family val="2"/><scheme val="minor"/></font></fonts>
 <fills count="1"><fill><patternFill patternType="none"/></fill></fills>
 <borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
 <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
 <cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>
</styleSheet>"""

    arc_parts: list[tuple[str, bytes]] = []

    ct_lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for idx in range(1, len(sheets) + 1):
        ct_lines.append(
            f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    ct_lines.append("</Types>")
    arc_parts.append(("[Content_Types].xml", "\n".join(ct_lines).encode("utf-8")))

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
    arc_parts.append(("_rels/.rels", root_rels.encode("utf-8")))

    for idx, (_raw_title, rows) in enumerate(sheets, start=1):
        ws_xml = _worksheet_xml_from_rows(rows)
        arc_parts.append((f"xl/worksheets/sheet{idx}.xml", ws_xml.encode("utf-8")))

    arc_parts.append(("xl/styles.xml", styles_xml.encode("utf-8")))

    rel_bits: list[str] = []
    for idx in range(1, len(sheets) + 1):
        rel_bits.append(
            f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>'
        )
    styles_rid = len(sheets) + 1
    rel_bits.append(
        f'<Relationship Id="rId{styles_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(rel_bits)
        + "</Relationships>"
    )
    arc_parts.append(("xl/_rels/workbook.xml.rels", wb_rels.encode("utf-8")))

    sheet_els: list[str] = []
    for idx, (raw_title, _) in enumerate(sheets, start=1):
        title = _sanitize_excel_sheet_name(raw_title, idx)
        sheet_els.append(
            f'<sheet name="{_xlsx_attr_text(title)}" sheetId="{idx}" r:id="rId{idx}"/>'
        )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        + "".join(sheet_els)
        + "</sheets></workbook>"
    )
    arc_parts.append(("xl/workbook.xml", workbook_xml.encode("utf-8")))

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in arc_parts:
            zf.writestr(name, data)


def _write_problematic_excel(path: str | Path, analyses: list[OrderAnalysis]) -> None:
    path = Path(path)

    prob_headers = [
        "Order",
        "SKUs on order",
        "Per-line routing (prefix rule)",
        "Whole-order route",
        "What is problematic",
        "Problem type (code)",
        "What to fix / action needed",
    ]
    prob_rows: list[list[str]] = [prob_headers]
    problematic = [a for a in analyses if a.outcome_label == "problematic"]
    for a in problematic:
        code = a.problem_code or ""
        prob_rows.append(
            [
                a.order_label,
                ", ".join(a.skus) if a.skus else "(empty)",
                _per_line_routing_summary(a.skus),
                f"{_warehouse_display(a.warehouse)} ({a.warehouse.value})",
                a.detail,
                code,
                _fix_guidance(code) if code else "",
            ]
        )

    n = len(analyses)
    ok = sum(1 for a in analyses if a.outcome_label == "successful to be sent")
    bad = n - ok
    sum_rows: list[list[str]] = [
        ["Metric", "Value"],
        ["Total orders analyzed", str(n)],
        ["Successful to be sent", str(ok)],
        ["Problematic", str(bad)],
    ]
    if n:
        sum_rows.append(["Successful % of total", f"{100.0 * ok / n:.1f}%"])
        sum_rows.append(["Problematic % of total", f"{100.0 * bad / n:.1f}%"])
    if bad:
        sum_rows.append(["", ""])
        sum_rows.append(["Problematic breakdown (count)", "Reason"])
        for reason, cnt in Counter(
            a.detail for a in analyses if a.outcome_label == "problematic"
        ).most_common():
            sum_rows.append([str(cnt), reason])

    _write_ooxml_xlsx(
        path,
        [
            ("Summary", sum_rows),
            ("Problematic orders", prob_rows),
        ],
    )
    print(f"Wrote Excel report: {path.resolve()}")


def _builtin_examples() -> list[OrderAnalysis]:
    examples: list[tuple[str, list[str]]] = [
        ("EU only", ["EU-WIDGET-01"]),
        ("US only", ["US-GADGET-02"]),
        ("Mixed EU + US products", ["EU-PART-03", "US-WIDGET-01"]),
        ("Unknown prefix only", ["UNKNOWN-001"]),
        ("US line + unknown SKU on same order", ["US-PART-03", "UNKNOWN-002"]),
        ("No SKUs", []),
    ]
    print("Built-in examples — each product, then whole order\n")
    analyses: list[OrderAnalysis] = []
    for title, skus in examples:
        print(f"  {title}")
        if not skus:
            print("    (no products)")
        else:
            for sku in skus:
                pw = route_product_sku(sku)
                print(
                    f"    product {sku!r} -> {_warehouse_display(pw)}  ({pw.value})"
                )
        a = analyze_order(title, skus)
        analyses.append(a)
        print(
            f"    >>> whole order -> {_warehouse_display(a.warehouse)}  ({a.warehouse.value})"
        )
        _print_order_verdict(a.outcome_label, a.detail)
        print()
    _print_descriptive_statistics(
        analyses, title="Descriptive statistics (built-in examples)"
    )
    return analyses


def main() -> None:
    p = argparse.ArgumentParser(
        description="Per-product and per-order warehouse routing (warehouse_router)."
    )
    p.add_argument(
        "orders",
        nargs="*",
        metavar="ORDER:skus",
        help="Per order: Label:comma,separated,SKUs",
    )
    p.add_argument(
        "-p",
        "--sku",
        action="append",
        default=[],
        dest="products",
        metavar="SKU",
        help="Single product SKU — where this one goes (repeatable)",
    )
    p.add_argument(
        "-e",
        "--examples",
        action="store_true",
        help="Print built-in examples, then process -p / ORDER:skus if any",
    )
    p.add_argument(
        "--excel",
        nargs="?",
        const="warehouse_problematic_orders.xlsx",
        default=None,
        metavar="PATH",
        help="Write problematic orders to an Excel file (default name if PATH omitted)",
    )
    args = p.parse_args()

    all_analyses: list[OrderAnalysis] = []
    show_examples = args.examples or (not args.orders and not args.products)

    if show_examples:
        all_analyses.extend(_builtin_examples())

    if args.products:
        print("Products (each SKU alone — prefix only):\n")
        for sku in args.products:
            w = route_product_sku(sku)
            print(f"  {sku!r} -> {_warehouse_display(w)}  ({w.value})")
        print()

    user_analyses: list[OrderAnalysis] = []
    if args.orders:
        print("Your orders — each product, then whole order:\n")
    for spec in args.orders:
        parsed = _parse_order_spec(spec)
        if parsed is None:
            continue
        name, skus = parsed
        print(f"{name}")
        if not skus:
            print("  (no products)")
        else:
            for sku in skus:
                pw = route_product_sku(sku)
                print(
                    f"  product {sku!r} -> {_warehouse_display(pw)}  ({pw.value})"
                )
        a = analyze_order(name, skus)
        user_analyses.append(a)
        all_analyses.append(a)
        print(
            f"  >>> whole order -> {_warehouse_display(a.warehouse)}  ({a.warehouse.value})"
        )
        _print_order_verdict(a.outcome_label, a.detail, indent="  ")
        print()

    if user_analyses:
        _print_descriptive_statistics(
            user_analyses, title="Descriptive statistics (your orders)"
        )

    if args.excel is not None:
        if not all_analyses:
            print(
                "No orders were analyzed; Excel not written. "
                "Pass ORDER:skus and/or run with default examples.",
                file=sys.stderr,
            )
        else:
            _write_problematic_excel(args.excel, all_analyses)


if __name__ == "__main__":
    main()
