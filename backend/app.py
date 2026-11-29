import os
import subprocess
import sys
from pathlib import Path

import uvicorn


def main() -> None:
    os.environ.setdefault("STORAGE_DIR", "/tmp/docint_blobs")
    Path(os.environ["STORAGE_DIR"]).mkdir(parents=True, exist_ok=True)

    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "app.workers.celery_app",
            "worker",
            "-Q",
            "default,ocr,ai",
            "-c",
            "2",
            "--loglevel=info",
        ]
    )
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "7860")),
    )


if __name__ == "__main__":
    main()
