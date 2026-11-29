import re
import statistics
from decimal import Decimal, InvalidOperation
from typing import Any

from rapidfuzz import fuzz

_PUNCT_RE = re.compile(r"[^\w\s]")
_SPACE_RE = re.compile(r"\s+")
_MONEY_FIELDS = ("subtotal", "tax", "discount", "other_charges", "total")
_TEXT_FIELDS = ("invoice_number", "supplier_name", "customer_name", "currency")
_ALL_FIELDS = (*_TEXT_FIELDS, "invoice_date", *_MONEY_FIELDS)


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    cleaned = _PUNCT_RE.sub(" ", value.casefold())
    return _SPACE_RE.sub(" ", cleaned).strip()


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        return Decimal(str(val))
    except InvalidOperation:
        return None


def field_match(field: str, pred: Any, truth: Any) -> bool:
    if truth is None:
        return pred is None
    if pred is None:
        return False
    if field in _MONEY_FIELDS:
        p_dec = _to_decimal(pred)
        t_dec = _to_decimal(truth)
        return p_dec is not None and t_dec is not None and abs(p_dec - t_dec) <= Decimal("0.005")
    if field == "invoice_date":
        return str(pred).strip()[:10] == str(truth).strip()[:10]
    return normalize_text(str(pred)) == normalize_text(str(truth))


def line_item_f1(
    pred_lines: list[dict[str, Any]],
    truth_lines: list[dict[str, Any]],
) -> tuple[float, float, float]:
    if not pred_lines and not truth_lines:
        return (1.0, 1.0, 1.0)
    if not pred_lines or not truth_lines:
        return (0.0, 0.0, 0.0)

    matched = 0
    used_truth: set[int] = set()
    for p in pred_lines:
        p_desc = normalize_text(p.get("description"))
        p_amt = _to_decimal(p.get("amount"))
        for idx, t in enumerate(truth_lines):
            if idx in used_truth:
                continue
            t_desc = normalize_text(t.get("description"))
            t_amt = _to_decimal(t.get("amount"))
            desc_ok = fuzz.token_set_ratio(p_desc, t_desc) >= 80.0
            amt_ok = (
                p_amt is not None
                and t_amt is not None
                and abs(p_amt - t_amt) <= Decimal("0.005")
            )
            if desc_ok and amt_ok:
                matched += 1
                used_truth.add(idx)
                break

    precision = matched / len(pred_lines)
    recall = matched / len(truth_lines)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return (precision, recall, f1)


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def _compute_group_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    non_corrupted = [r for r in records if not r.get("expect_failure")]
    corrupted = [r for r in records if r.get("expect_failure")]

    field_stats: dict[str, dict[str, float | int | None]] = {}
    for f in _ALL_FIELDS:
        non_null_total = 0
        non_null_correct = 0
        null_total = 0
        null_hallucinated = 0
        for r in non_corrupted:
            truth_val = r.get("truth", {}).get(f)
            pred_val = r.get("predicted", {}).get(f)
            if truth_val is None:
                null_total += 1
                if pred_val is not None:
                    null_hallucinated += 1
            else:
                non_null_total += 1
                if field_match(f, pred_val, truth_val):
                    non_null_correct += 1
        field_stats[f] = {
            "support": non_null_total,
            "accuracy": round(non_null_correct / non_null_total, 4) if non_null_total else None,
            "null_support": null_total,
            "hallucination_rate": round(null_hallucinated / null_total, 4) if null_total else None,
        }

    f1_scores = [
        line_item_f1(
            r.get("predicted", {}).get("line_items", []),
            r.get("truth", {}).get("line_items", []),
        )[2]
        for r in non_corrupted
        if r.get("truth", {}).get("line_items") is not None
    ]

    succeeded = sum(1 for r in non_corrupted if r.get("status") not in ("failed", "error"))
    failed_all = sum(1 for r in records if r.get("status") == "failed")
    corrupt_ok = sum(
        1
        for r in corrupted
        if r.get("status") == "failed"
        and (
            not r.get("expected_error_code")
            or r.get("error_code") == r.get("expected_error_code")
        )
    )

    rule_tp: dict[str, int] = {}
    rule_fp: dict[str, int] = {}
    rule_fn: dict[str, int] = {}
    for r in non_corrupted:
        exp_rules = set(r.get("expected_issues", []))
        got_rules = set(r.get("predicted_issues", []))
        for code in exp_rules | got_rules:
            if code in exp_rules and code in got_rules:
                rule_tp[code] = rule_tp.get(code, 0) + 1
            elif code in got_rules:
                rule_fp[code] = rule_fp.get(code, 0) + 1
            else:
                rule_fn[code] = rule_fn.get(code, 0) + 1

    validation_detection = {}
    for code in sorted(set(rule_tp) | set(rule_fp) | set(rule_fn)):
        tp = rule_tp.get(code, 0)
        fp = rule_fp.get(code, 0)
        fn = rule_fn.get(code, 0)
        validation_detection[code] = {
            "precision": round(tp / (tp + fp), 4) if (tp + fp) else None,
            "recall": round(tp / (tp + fn), 4) if (tp + fn) else None,
            "tp": tp,
            "fp": fp,
            "fn": fn,
        }

    wrong_docs = 0
    wrong_flagged = 0
    clean_docs = 0
    clean_flagged = 0
    for r in non_corrupted:
        truth = r.get("truth", {})
        pred = r.get("predicted", {})
        has_wrong = any(
            not field_match(f, pred.get(f), truth.get(f))
            for f in _ALL_FIELDS
            if truth.get(f) is not None
        )
        flagged = r.get("status") == "needs_review" or r.get("review_status") == "needs_review"
        if has_wrong:
            wrong_docs += 1
            if flagged:
                wrong_flagged += 1
        else:
            clean_docs += 1
            if flagged:
                clean_flagged += 1

    wall_times = [float(r["wall_ms"]) for r in records if r.get("wall_ms") is not None]
    return {
        "count": len(records),
        "non_corrupted_count": len(non_corrupted),
        "corrupted_count": len(corrupted),
        "document_success_rate": (
            round(succeeded / len(non_corrupted), 4) if non_corrupted else None
        ),
        "failure_rate": round(failed_all / len(records), 4) if records else None,
        "correct_failure_rate": round(corrupt_ok / len(corrupted), 4) if corrupted else None,
        "line_item_f1_mean": round(statistics.mean(f1_scores), 4) if f1_scores else None,
        "fields": field_stats,
        "validation_detection": validation_detection,
        "review_routing": {
            "risk_recall": round(wrong_flagged / wrong_docs, 4) if wrong_docs else None,
            "false_alarm_rate": round(clean_flagged / clean_docs, 4) if clean_docs else None,
        },
        "latency_ms": {
            "p50": _percentile(wall_times, 50),
            "p95": _percentile(wall_times, 95),
        },
    }


def compute_eval_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        groups.setdefault(str(r.get("group", "unknown")), []).append(r)
    return {
        "overall": _compute_group_metrics(records),
        "by_group": {g: _compute_group_metrics(items) for g, items in sorted(groups.items())},
    }
