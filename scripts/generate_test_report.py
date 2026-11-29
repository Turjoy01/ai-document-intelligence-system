import subprocess
from datetime import UTC, datetime
from pathlib import Path


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    backend_dir = repo_root / "backend"
    proc = subprocess.run(
        ["python", "-m", "pytest", "tests/unit", "--cov=app/services", "--cov-report=term-missing"],
        cwd=backend_dir,
        capture_output=True,
        text=True,
    )
    out = [
        "# Automated Test Results",
        "",
        f"- **Generated at**: {datetime.now(UTC).isoformat()}",
        f"- **Exit code**: `{proc.returncode}`",
        "",
        "```text",
        proc.stdout.strip(),
        "```",
    ]
    if proc.stderr.strip():
        out.extend(["", "## Stderr", "```text", proc.stderr.strip(), "```"])
    target = repo_root / "docs" / "TEST_RESULTS.md"
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"Wrote {target} (exit={proc.returncode})")


if __name__ == "__main__":
    main()
