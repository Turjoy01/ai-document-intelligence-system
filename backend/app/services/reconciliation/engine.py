from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from rapidfuzz import fuzz

from app.db.models import Invoice


@dataclass(frozen=True, slots=True)
class ReconcileRow:
    comparison_type: str
    match_key: str
    left_invoice_id: UUID | None
    right_invoice_id: UUID | None
    field: str
    left_value: str | None
    right_value: str | None
    difference: Decimal | None
    status: str
    requires_review: bool


def _key_for(inv: Invoice) -> str | None:
    if inv.supplier_norm and inv.invoice_number_norm:
        return f"{inv.supplier_norm}|{inv.invoice_number_norm}"
    return None


def _dec_str(val: Decimal | None) -> str | None:
    return f"{val:.2f}" if val is not None else None


def _compare_money(
    *,
    comparison_type: str,
    match_key: str,
    left_id: UUID,
    right_id: UUID,
    field: str,
    left_val: Decimal | None,
    right_val: Decimal | None,
    tolerance: Decimal,
) -> ReconcileRow:
    if left_val is None and right_val is None:
        return ReconcileRow(
            comparison_type, match_key, left_id, right_id, field, None, None, None, "match", False
        )
    if left_val is None or right_val is None:
        return ReconcileRow(
            comparison_type,
            match_key,
            left_id,
            right_id,
            field,
            _dec_str(left_val),
            _dec_str(right_val),
            None,
            "mismatch",
            True,
        )
    diff = (right_val - left_val).quantize(Decimal("0.0001"))
    is_match = abs(diff) <= tolerance
    return ReconcileRow(
        comparison_type=comparison_type,
        match_key=match_key,
        left_invoice_id=left_id,
        right_invoice_id=right_id,
        field=field,
        left_value=_dec_str(left_val),
        right_value=_dec_str(right_val),
        difference=diff,
        status="match" if is_match else "mismatch",
        requires_review=not is_match,
    )


def _compare_pair(
    left: Invoice,
    right: Invoice,
    *,
    comparison_type: str,
    match_key: str,
    tolerance: Decimal,
) -> list[ReconcileRow]:
    rows: list[ReconcileRow] = []

    l_date = left.invoice_date.isoformat() if left.invoice_date else None
    r_date = right.invoice_date.isoformat() if right.invoice_date else None
    date_match = l_date == r_date
    rows.append(
        ReconcileRow(
            comparison_type,
            match_key,
            left.id,
            right.id,
            "invoice_date",
            l_date,
            r_date,
            None,
            "match" if date_match else "mismatch",
            not date_match,
        )
    )

    l_cur = (left.currency or "").upper() or None
    r_cur = (right.currency or "").upper() or None
    cur_match = l_cur == r_cur
    rows.append(
        ReconcileRow(
            comparison_type,
            match_key,
            left.id,
            right.id,
            "currency",
            l_cur,
            r_cur,
            None,
            "match" if cur_match else "mismatch",
            not cur_match,
        )
    )

    if l_cur and r_cur and l_cur != r_cur:
        return rows

    for fname in ("subtotal", "tax", "total"):
        rows.append(
            _compare_money(
                comparison_type=comparison_type,
                match_key=match_key,
                left_id=left.id,
                right_id=right.id,
                field=fname,
                left_val=getattr(left, fname),
                right_val=getattr(right, fname),
                tolerance=tolerance,
            )
        )

    l_lines = left.line_items or []
    r_lines = right.line_items or []
    cnt_match = len(l_lines) == len(r_lines)
    rows.append(
        ReconcileRow(
            comparison_type,
            match_key,
            left.id,
            right.id,
            "line_item_count",
            str(len(l_lines)),
            str(len(r_lines)),
            Decimal(len(r_lines) - len(l_lines)),
            "match" if cnt_match else "mismatch",
            not cnt_match,
        )
    )

    used_right: set[int] = set()
    for idx, l_item in enumerate(l_lines, start=1):
        best_j: int | None = None
        best_score = -1.0
        l_desc = (l_item.description or "").strip().lower()
        for j, r_item in enumerate(r_lines):
            if j in used_right:
                continue
            r_desc = (r_item.description or "").strip().lower()
            score = fuzz.token_set_ratio(l_desc, r_desc) if l_desc and r_desc else 0.0
            if score >= 85.0 and score > best_score:
                best_score = score
                best_j = j
        if best_j is None:
            rows.append(
                ReconcileRow(
                    comparison_type,
                    match_key,
                    left.id,
                    right.id,
                    f"line_item[{idx}]",
                    _dec_str(l_item.amount),
                    None,
                    None,
                    "missing_right",
                    True,
                )
            )
        else:
            used_right.add(best_j)
            rows.append(
                _compare_money(
                    comparison_type=comparison_type,
                    match_key=match_key,
                    left_id=left.id,
                    right_id=right.id,
                    field=f"line_item[{idx}].amount",
                    left_val=l_item.amount,
                    right_val=r_lines[best_j].amount,
                    tolerance=tolerance,
                )
            )
    return rows


def reconcile_invoice_sets(
    left_invoices: list[Invoice],
    right_invoices: list[Invoice],
    *,
    comparison_type: str,
    tolerance: Decimal = Decimal("0.01"),
) -> list[ReconcileRow]:
    results: list[ReconcileRow] = []
    left_map: dict[str, list[Invoice]] = {}
    right_map: dict[str, list[Invoice]] = {}
    left_unkeyed: list[Invoice] = []
    right_unkeyed: list[Invoice] = []

    for inv in left_invoices:
        k = _key_for(inv)
        if k:
            left_map.setdefault(k, []).append(inv)
        else:
            left_unkeyed.append(inv)

    for inv in right_invoices:
        k = _key_for(inv)
        if k:
            right_map.setdefault(k, []).append(inv)
        else:
            right_unkeyed.append(inv)

    all_keys = sorted(set(left_map) | set(right_map))
    for key in all_keys:
        l_list = left_map.get(key, [])
        r_list = right_map.get(key, [])
        if not l_list:
            for r_inv in r_list:
                results.append(
                    ReconcileRow(
                        comparison_type,
                        key,
                        None,
                        r_inv.id,
                        "invoice",
                        None,
                        r_inv.invoice_number or str(r_inv.id),
                        None,
                        "missing_left",
                        True,
                    )
                )
            continue
        if not r_list:
            for l_inv in l_list:
                results.append(
                    ReconcileRow(
                        comparison_type,
                        key,
                        l_inv.id,
                        None,
                        "invoice",
                        l_inv.invoice_number or str(l_inv.id),
                        None,
                        None,
                        "missing_right",
                        True,
                    )
                )
            continue
        if len(l_list) > 1 or len(r_list) > 1:
            results.append(
                ReconcileRow(
                    comparison_type,
                    key,
                    l_list[0].id,
                    r_list[0].id,
                    "duplicate_key",
                    str(len(l_list)),
                    str(len(r_list)),
                    None,
                    "mismatch",
                    True,
                )
            )
            continue
        results.extend(
            _compare_pair(
                l_list[0],
                r_list[0],
                comparison_type=comparison_type,
                match_key=key,
                tolerance=tolerance,
            )
        )

    matched_right_unkeyed: set[int] = set()
    for l_inv in left_unkeyed:
        matched_idx: int | None = None
        for idx, r_inv in enumerate(right_unkeyed):
            if idx in matched_right_unkeyed:
                continue
            if (
                l_inv.supplier_norm
                and l_inv.supplier_norm == r_inv.supplier_norm
                and l_inv.invoice_date == r_inv.invoice_date
                and l_inv.total is not None
                and r_inv.total is not None
                and abs(l_inv.total - r_inv.total) <= tolerance
            ):
                matched_idx = idx
                break
        mkey = f"{l_inv.supplier_norm or 'unknown'}|unnumbered:{l_inv.id}"
        if matched_idx is not None:
            matched_right_unkeyed.add(matched_idx)
            results.extend(
                _compare_pair(
                    l_inv,
                    right_unkeyed[matched_idx],
                    comparison_type=comparison_type,
                    match_key=mkey,
                    tolerance=tolerance,
                )
            )
        else:
            results.append(
                ReconcileRow(
                    comparison_type,
                    mkey,
                    l_inv.id,
                    None,
                    "invoice",
                    _dec_str(l_inv.total),
                    None,
                    None,
                    "missing_right",
                    True,
                )
            )

    for idx, r_inv in enumerate(right_unkeyed):
        if idx not in matched_right_unkeyed:
            mkey = f"{r_inv.supplier_norm or 'unknown'}|unnumbered:{r_inv.id}"
            results.append(
                ReconcileRow(
                    comparison_type,
                    mkey,
                    None,
                    r_inv.id,
                    "invoice",
                    None,
                    _dec_str(r_inv.total),
                    None,
                    "missing_left",
                    True,
                )
            )

    return results


def group_reconcile_results(rows: list[Any]) -> dict[str, Any]:
    """Aggregate per-field ReconciliationResult rows into UI-friendly grouped format."""
    grouped: dict[tuple[str, str | None, str | None], dict[str, Any]] = {}
    for row in rows:
        l_id = str(row.left_invoice_id) if row.left_invoice_id else None
        r_id = str(row.right_invoice_id) if row.right_invoice_id else None
        gk = (row.match_key, l_id, r_id)
        entry = grouped.setdefault(
            gk,
            {
                "id": str(row.id) if hasattr(row, "id") else None,
                "match_key": row.match_key,
                "left_invoice_id": l_id,
                "right_invoice_id": r_id,
                "status": "match",
                "requires_review": False,
                "diffs": {},
            },
        )
        entry["diffs"][row.field] = {
            "left": row.left_value,
            "right": row.right_value,
            "difference": str(row.difference) if row.difference is not None else None,
            "status": row.status,
        }
        if row.requires_review:
            entry["requires_review"] = True
        if row.status in ("missing_left", "missing_right"):
            entry["status"] = row.status
        elif row.status == "mismatch" and entry["status"] == "match":
            entry["status"] = "mismatch"

    items = list(grouped.values())
    summary = {
        "matched": sum(1 for i in items if i["status"] == "match"),
        "mismatched": sum(1 for i in items if i["status"] == "mismatch"),
        "missing_left": sum(1 for i in items if i["status"] == "missing_left"),
        "missing_right": sum(1 for i in items if i["status"] == "missing_right"),
    }
    return {"summary": summary, "results": items}
