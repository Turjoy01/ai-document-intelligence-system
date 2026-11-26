import subprocess

import pytest
from sqlalchemy import create_engine, text

from app.core.config import get_settings


@pytest.mark.integration
def test_alembic_upgrade_and_downgrade() -> None:
    settings = get_settings()
    res_down = subprocess.run(["alembic", "downgrade", "base"], capture_output=True, text=True)
    assert res_down.returncode == 0, res_down.stderr

    res_up = subprocess.run(["alembic", "upgrade", "head"], capture_output=True, text=True)
    assert res_up.returncode == 0, res_up.stderr

    engine = create_engine(settings.database_url_sync)
    with engine.connect() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
    expected = {
        "documents",
        "document_pages",
        "invoices",
        "invoice_line_items",
        "validation_issues",
        "corrections",
        "processing_events",
        "reconciliation_results",
        "alembic_version",
    }
    assert expected.issubset(tables)
