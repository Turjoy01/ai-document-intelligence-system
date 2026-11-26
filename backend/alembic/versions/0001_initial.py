"""Initial schema matching docs/03_DATABASE_SCHEMA.md.

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-27
"""

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    op.execute("CREATE TYPE file_kind AS ENUM ('pdf','image','xlsx','xls','csv')")
    op.execute(
        "CREATE TYPE doc_status AS ENUM "
        "('queued','processing','completed','completed_with_issues','needs_review','failed')"
    )
    op.execute("CREATE TYPE review_status AS ENUM ('auto_ok','needs_review','reviewed','rejected')")
    op.execute("CREATE TYPE issue_severity AS ENUM ('error','warning','info')")
    op.execute("CREATE TYPE stage_status AS ENUM ('started','succeeded','failed','retry','skipped')")
    op.execute("CREATE TYPE page_source AS ENUM ('native','ocr','sheet','failed')")

    op.execute(
        """
        CREATE TABLE documents (
          id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          original_name   text NOT NULL,
          storage_key     text NOT NULL,
          sha256          char(64) NOT NULL,
          mime_type       text NOT NULL,
          kind            file_kind NOT NULL,
          size_bytes      bigint NOT NULL,
          page_count      int,
          status          doc_status NOT NULL DEFAULT 'queued',
          current_stage   text,
          progress        numeric(5,2) NOT NULL DEFAULT 0,
          error_code      text,
          error_message   text,
          attempts        int NOT NULL DEFAULT 0,
          duplicate_of    uuid REFERENCES documents(id),
          uploaded_at     timestamptz NOT NULL DEFAULT now(),
          started_at      timestamptz,
          finished_at     timestamptz,
          total_ms        int,
          ocr_ms          int,
          ai_ms           int
        )
        """
    )
    op.execute("CREATE INDEX ix_documents_status ON documents(status)")
    op.execute("CREATE INDEX ix_documents_sha ON documents(sha256)")
    op.execute("CREATE INDEX ix_documents_uploaded ON documents(uploaded_at DESC)")

    op.execute(
        """
        CREATE TABLE document_pages (
          id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          document_id   uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          page_number   int NOT NULL,
          sheet_name    text,
          source        page_source NOT NULL,
          text          text,
          char_count    int NOT NULL DEFAULT 0,
          ocr_confidence numeric(5,2),
          quality_score numeric(4,3),
          warnings      jsonb NOT NULL DEFAULT '[]',
          duration_ms   int,
          text_tsv      tsvector GENERATED ALWAYS AS (to_tsvector('simple', coalesce(text,''))) STORED,
          UNIQUE (document_id, page_number)
        )
        """
    )
    op.execute("CREATE INDEX ix_pages_doc ON document_pages(document_id, page_number)")
    op.execute("CREATE INDEX ix_pages_tsv ON document_pages USING gin(text_tsv)")

    op.execute(
        """
        CREATE TABLE invoices (
          id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          document_id            uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          span_index             int NOT NULL DEFAULT 0,
          page_start             int,
          page_end               int,
          sheet_name             text,
          invoice_number         text,
          invoice_number_norm    text,
          invoice_date           date,
          due_date               date,
          supplier_name          text,
          supplier_norm          text,
          customer_name          text,
          currency               char(3),
          subtotal               numeric(18,4),
          tax                    numeric(18,4),
          discount               numeric(18,4),
          other_charges          numeric(18,4),
          total                  numeric(18,4),
          extraction_method      text NOT NULL,
          overall_confidence     numeric(4,3),
          review_status          review_status NOT NULL DEFAULT 'needs_review',
          field_meta             jsonb NOT NULL DEFAULT '{}',
          raw_llm_output         jsonb,
          segmentation_uncertain boolean NOT NULL DEFAULT false,
          created_at             timestamptz NOT NULL DEFAULT now(),
          updated_at             timestamptz NOT NULL DEFAULT now(),
          search_tsv             tsvector GENERATED ALWAYS AS (
            to_tsvector('simple',
              coalesce(invoice_number,'')||' '||coalesce(supplier_name,'')||' '||coalesce(customer_name,''))
          ) STORED,
          UNIQUE (document_id, span_index)
        )
        """
    )
    op.execute("CREATE INDEX ix_inv_dup ON invoices(supplier_norm, invoice_number_norm)")
    op.execute("CREATE INDEX ix_inv_date ON invoices(invoice_date)")
    op.execute("CREATE INDEX ix_inv_total ON invoices(total)")
    op.execute("CREATE INDEX ix_inv_status ON invoices(review_status)")
    op.execute("CREATE INDEX ix_inv_tsv ON invoices USING gin(search_tsv)")
    op.execute("CREATE INDEX ix_inv_supplier_trgm ON invoices USING gin(supplier_name gin_trgm_ops)")
    op.execute("CREATE INDEX ix_inv_number_trgm ON invoices USING gin(invoice_number gin_trgm_ops)")

    op.execute(
        """
        CREATE TABLE invoice_line_items (
          id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          invoice_id  uuid NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
          line_no     int NOT NULL,
          description text,
          quantity    numeric(18,4),
          unit_price  numeric(18,4),
          amount      numeric(18,4),
          tax_rate    numeric(7,4),
          meta        jsonb NOT NULL DEFAULT '{}',
          UNIQUE (invoice_id, line_no)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE validation_issues (
          id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          invoice_id  uuid REFERENCES invoices(id) ON DELETE CASCADE,
          rule_code   text NOT NULL,
          severity    issue_severity NOT NULL,
          field       text,
          message     text NOT NULL,
          expected    text,
          actual      text,
          resolved    boolean NOT NULL DEFAULT false,
          created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_issue_inv ON validation_issues(invoice_id)")
    op.execute("CREATE INDEX ix_issue_rule ON validation_issues(rule_code, resolved)")

    op.execute(
        """
        CREATE TABLE corrections (
          id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          invoice_id   uuid NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
          field        text NOT NULL,
          old_value    text,
          new_value    text,
          reason       text,
          corrected_by text NOT NULL,
          corrected_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE processing_events (
          id          bigserial PRIMARY KEY,
          document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
          stage       text NOT NULL,
          chunk_idx   int,
          status      stage_status NOT NULL,
          message     text,
          duration_ms int,
          meta        jsonb NOT NULL DEFAULT '{}',
          created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_events_doc ON processing_events(document_id, created_at)")

    op.execute(
        """
        CREATE TABLE reconciliation_results (
          id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          comparison_type  text NOT NULL,
          match_key        text NOT NULL,
          left_invoice_id  uuid REFERENCES invoices(id) ON DELETE CASCADE,
          right_invoice_id uuid REFERENCES invoices(id) ON DELETE CASCADE,
          field            text NOT NULL,
          left_value       text,
          right_value      text,
          difference       numeric(18,4),
          status           text NOT NULL,
          requires_review  boolean NOT NULL DEFAULT false,
          created_at       timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_recon_key ON reconciliation_results(match_key)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS reconciliation_results")
    op.execute("DROP TABLE IF EXISTS processing_events")
    op.execute("DROP TABLE IF EXISTS corrections")
    op.execute("DROP TABLE IF EXISTS validation_issues")
    op.execute("DROP TABLE IF EXISTS invoice_line_items")
    op.execute("DROP TABLE IF EXISTS invoices")
    op.execute("DROP TABLE IF EXISTS document_pages")
    op.execute("DROP TABLE IF EXISTS documents")

    op.execute("DROP TYPE IF EXISTS page_source")
    op.execute("DROP TYPE IF EXISTS stage_status")
    op.execute("DROP TYPE IF EXISTS issue_severity")
    op.execute("DROP TYPE IF EXISTS review_status")
    op.execute("DROP TYPE IF EXISTS doc_status")
    op.execute("DROP TYPE IF EXISTS file_kind")
