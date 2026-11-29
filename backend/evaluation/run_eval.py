import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from evaluation.metrics import compute_eval_metrics

_TERMINAL_STATUSES = frozenset({"completed", "completed_with_issues", "needs_review", "failed"})


def _git_commit() -> str:
    try:
        return (
            subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True)
            .strip()
        )
    except Exception:
        return "unknown"


def _render_report(
    *,
    env_info: dict[str, Any],
    metrics: dict[str, Any],
    provider: str,
    incomplete: bool,
    failures: list[dict[str, Any]],
) -> str:
    ov = metrics["overall"]
    lines = [
        "# DocInt Evaluation Report",
        "",
        f"- **Generated at**: {env_info['timestamp']}",
        f"- **Git commit**: `{env_info['git_commit']}`",
        f"- **Provider**: `{provider}`",
        f"- **Dataset SHA-256**: `{env_info['dataset_sha256']}`",
        f"- **Environment**: {env_info['os']} / Python {env_info['python']} / "
        f"{env_info['cpu_count']} cores",
        f"- **Run status**: {'INCOMPLETE (timed out)' if incomplete else 'COMPLETE'}",
        "",
        "## Headline Metrics (Measured)",
        "| Metric | Value |",
        "|---|---|",
        f"| Total documents | {ov['count']} |",
        f"| Document success rate | {ov['document_success_rate']} |",
        f"| Failure rate | {ov['failure_rate']} |",
        f"| Correct failure rate (corrupted) | {ov['correct_failure_rate']} |",
        f"| Line-item F1 (mean) | {ov['line_item_f1_mean']} |",
        f"| Latency p50 / p95 (ms) | {ov['latency_ms']['p50']} / {ov['latency_ms']['p95']} |",
        "",
        "## Per-Field Accuracy (Overall)",
        "| Field | Support | Accuracy | Null Support | Hallucination Rate |",
        "|---|---|---|---|---|",
    ]
    for fname, st in ov["fields"].items():
        lines.append(
            f"| {fname} | {st['support']} | {st['accuracy']} | "
            f"{st['null_support']} | {st['hallucination_rate']} |"
        )
    lines.extend(
        [
            "",
            "## Per-Group Summary",
            "| Group | Count | Success Rate | p50 ms |",
            "|---|---|---|---|",
        ]
    )
    for grp, gm in metrics["by_group"].items():
        lines.append(
            f"| {grp} | {gm['count']} | {gm['document_success_rate']} | {gm['latency_ms']['p50']} |"
        )
    lines.extend(["", "## Failure Analysis (Sample)"])
    for fail in failures[:10]:
        lines.append(
            f"- `{fail['file']}` ({fail['group']}): status={fail['status']} "
            f"error_code={fail.get('error_code')}"
        )
    lines.extend(
        [
            "",
            "## Limitations",
            "- Synthetic dataset generated via `evaluation/generate_dataset.py` is cleaner than "
            "real-world scanned invoices.",
            "- Results from `provider=mock` measure pipeline/regex/validation mechanics, "
            "not live LLM accuracy.",
        ]
    )
    return "\n".join(lines) + "\n"


def run_evaluation(
    *,
    dataset_dir: Path,
    api_url: str,
    api_key: str,
    provider: str,
    out_dir: Path,
    timeout_sec: int = 300,
    include_stress: bool = False,
) -> int:
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    headers = {"X-API-Key": api_key}

    records: list[dict[str, Any]] = []
    incomplete = False

    with httpx.Client(base_url=api_url.rstrip("/"), headers=headers, timeout=60.0) as client:
        for entry in manifest["entries"]:
            if entry["group"] == "stress" and not include_stress:
                continue
            fpath = dataset_dir / entry["file"]
            truth_obj = json.loads((dataset_dir / entry["truth_file"]).read_text(encoding="utf-8"))
            t0 = time.perf_counter()

            for _attempt in range(5):
                with fpath.open("rb") as fh:
                    resp = client.post("/api/v1/documents", files={"files": (fpath.name, fh)})
                if resp.status_code != 429:
                    break
                time.sleep(2.5)
            if resp.status_code not in (200, 202):
                records.append(
                    {
                        **truth_obj,
                        "file": entry["file"],
                        "status": "failed",
                        "error_code": f"HTTP_{resp.status_code}",
                        "wall_ms": round((time.perf_counter() - t0) * 1000, 2),
                    }
                )
                continue

            body = resp.json()
            if body.get("rejected"):
                rej = body["rejected"][0]
                records.append(
                    {
                        **truth_obj,
                        "file": entry["file"],
                        "status": "failed",
                        "error_code": rej.get("error_code"),
                        "wall_ms": round((time.perf_counter() - t0) * 1000, 2),
                    }
                )
                continue

            doc_id = body["items"][0]["document_id"]
            deadline = time.monotonic() + timeout_sec
            status_payload: dict[str, Any] = {}
            while time.monotonic() < deadline:
                st_resp = client.get(f"/api/v1/documents/{doc_id}/status")
                status_payload = st_resp.json()
                if status_payload.get("status") in _TERMINAL_STATUSES:
                    break
                time.sleep(0.5)
            else:
                incomplete = True

            wall_ms = round((time.perf_counter() - t0) * 1000, 2)
            pred: dict[str, Any] = {}
            pred_issues: list[str] = []
            review_status = None

            inv_list = client.get("/api/v1/invoices?limit=10").json().get("items", [])
            doc_invs = [it for it in inv_list if it.get("document_id") == doc_id]
            if doc_invs:
                inv_detail = client.get(f"/api/v1/invoices/{doc_invs[0]['id']}").json()
                pred = inv_detail
                review_status = inv_detail.get("review_status")
                pred_issues = [iss["rule_code"] for iss in inv_detail.get("issues", [])]

            records.append(
                {
                    **truth_obj,
                    "file": entry["file"],
                    "document_id": doc_id,
                    "status": status_payload.get("status", "timeout"),
                    "error_code": status_payload.get("error_code"),
                    "review_status": review_status,
                    "predicted": pred,
                    "predicted_issues": pred_issues,
                    "wall_ms": wall_ms,
                }
            )

    metrics = compute_eval_metrics(records)
    env_info = {
        "timestamp": datetime.now(UTC).isoformat(),
        "git_commit": _git_commit(),
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "dataset_sha256": manifest["dataset_sha256"],
        "provider": provider,
    }
    (out_dir / "results.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    with (out_dir / "per_document.csv").open("w", newline="", encoding="utf-8") as cf:
        writer = csv.DictWriter(
            cf, fieldnames=["file", "group", "status", "error_code", "review_status", "wall_ms"]
        )
        writer.writeheader()
        for r in records:
            writer.writerow({k: r.get(k) for k in writer.fieldnames})

    failures = [r for r in records if r.get("status") == "failed" and not r.get("expect_failure")]
    report_md = _render_report(
        env_info=env_info,
        metrics=metrics,
        provider=provider,
        incomplete=incomplete,
        failures=failures,
    )
    (out_dir / "evaluation_report.md").write_text(report_md, encoding="utf-8")
    return 1 if incomplete else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run DocInt evaluation against live API")
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/datasets/v1"))
    parser.add_argument("--provider", default="mock")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument(
        "--api-key", default=os.getenv("API_KEY", "dev-docint-secret-key-change-me")
    )
    parser.add_argument("--out", type=Path, default=Path("evaluation/reports/latest"))
    parser.add_argument("--include-stress", action="store_true")
    args = parser.parse_args()
    code = run_evaluation(
        dataset_dir=args.dataset,
        api_url=args.api,
        api_key=args.api_key,
        provider=args.provider,
        out_dir=args.out,
        include_stress=args.include_stress,
    )
    raise SystemExit(code)


if __name__ == "__main__":
    main()
