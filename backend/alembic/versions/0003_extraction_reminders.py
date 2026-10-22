"""Add versioned extraction and reminder delivery history.

Revision ID: 0003_extraction_reminders
Revises: 0002_compliance_controls
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0003_extraction_reminders"
down_revision = "0002_compliance_controls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "extraction_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "case_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cases.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("run_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "reprocess_only",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "triggered_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("model_version", sa.String(length=128), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("source_pdf_sha256", sa.String(length=64), nullable=True),
        sa.Column("result_data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_message", sa.String(length=2000), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("case_id", "run_number", name="uq_extraction_case_run_number"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="ck_extraction_run_status",
        ),
        sa.CheckConstraint("run_number > 0", name="ck_extraction_run_number_positive"),
    )
    op.create_index(
        "ix_extraction_runs_case_created",
        "extraction_runs",
        ["case_id", "created_at"],
    )

    op.create_table(
        "extraction_field_decisions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("extraction_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "directive_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("directives.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("field_name", sa.String(length=64), nullable=False),
        sa.Column("old_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("accepted_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "accepted_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=2000), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "run_id", "directive_id", "field_name", name="uq_extraction_field_decision"
        ),
        sa.CheckConstraint(
            "field_name IN ('directive_text', 'source_paragraph', 'confidence_score', "
            "'owner_designation', 'owner_department', 'deadline', 'deadline_basis', "
            "'requires_human_review', 'directive_type', 'is_enforceable', "
            "'legal_confidence', 'deadline_convention', 'notes')",
            name="ck_extraction_field_name",
        ),
        sa.CheckConstraint("length(trim(reason)) >= 3", name="ck_extraction_field_reason"),
    )

    op.create_table(
        "reminder_deliveries",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "directive_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("directives.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("milestone_days_before", sa.Integer(), nullable=False),
        sa.Column("deadline_snapshot", sa.Date(), nullable=True),
        sa.Column("recipient", sa.String(length=320), nullable=True),
        sa.Column("recipient_role", sa.String(length=32), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("failure_reason", sa.String(length=2000), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "dedupe_key", "attempt_number", name="uq_reminder_delivery_attempt"
        ),
        sa.CheckConstraint(
            "status IN ('sending', 'sent', 'failed', 'cancelled')",
            name="ck_reminder_delivery_status",
        ),
        sa.CheckConstraint("attempt_number > 0", name="ck_reminder_attempt_positive"),
    )
    op.create_index(
        "ix_reminder_deliveries_directive",
        "reminder_deliveries",
        ["directive_id"],
    )

    op.execute(
        """
        DROP TRIGGER IF EXISTS trg_set_updated_at_extraction_runs ON extraction_runs;
        CREATE TRIGGER trg_set_updated_at_extraction_runs
        BEFORE UPDATE ON extraction_runs
        FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        DROP TRIGGER IF EXISTS trg_set_updated_at_reminder_deliveries ON reminder_deliveries;
        CREATE TRIGGER trg_set_updated_at_reminder_deliveries
        BEFORE UPDATE ON reminder_deliveries
        FOR EACH ROW EXECUTE FUNCTION set_updated_at();

        CREATE OR REPLACE FUNCTION extraction_history_immutable()
        RETURNS TRIGGER AS $$
        BEGIN
            IF OLD.status IN ('succeeded', 'failed')
                AND (OLD.result_data IS DISTINCT FROM NEW.result_data
                     OR OLD.case_id IS DISTINCT FROM NEW.case_id
                     OR OLD.run_number IS DISTINCT FROM NEW.run_number
                     OR OLD.model_name IS DISTINCT FROM NEW.model_name
                     OR OLD.model_version IS DISTINCT FROM NEW.model_version
                     OR OLD.prompt_version IS DISTINCT FROM NEW.prompt_version
                     OR OLD.source_pdf_sha256 IS DISTINCT FROM NEW.source_pdf_sha256
                     OR OLD.triggered_by IS DISTINCT FROM NEW.triggered_by
                     OR OLD.status IS DISTINCT FROM NEW.status
                     OR OLD.reprocess_only IS DISTINCT FROM NEW.reprocess_only
                     OR OLD.error_message IS DISTINCT FROM NEW.error_message) THEN
                RAISE EXCEPTION 'completed extraction result is immutable';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        CREATE TRIGGER trg_extraction_runs_result_immutable
        BEFORE UPDATE ON extraction_runs
        FOR EACH ROW EXECUTE FUNCTION extraction_history_immutable();

        CREATE OR REPLACE FUNCTION extraction_runs_no_delete()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'extraction run history is append-only';
        END;
        $$ LANGUAGE plpgsql;
        CREATE TRIGGER trg_extraction_runs_no_delete
        BEFORE DELETE ON extraction_runs
        FOR EACH ROW EXECUTE FUNCTION extraction_runs_no_delete();

        CREATE OR REPLACE FUNCTION extraction_decisions_immutable()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'extraction field decisions are append-only';
        END;
        $$ LANGUAGE plpgsql;
        CREATE TRIGGER trg_extraction_field_decisions_immutable
        BEFORE UPDATE OR DELETE ON extraction_field_decisions
        FOR EACH ROW EXECUTE FUNCTION extraction_decisions_immutable();
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM extraction_runs)
                OR EXISTS (SELECT 1 FROM extraction_field_decisions)
                OR EXISTS (SELECT 1 FROM reminder_deliveries) THEN
                RAISE EXCEPTION
                    'Cannot downgrade extraction/reminder migration while history rows exist';
            END IF;
        END
        $$;
        DROP TRIGGER IF EXISTS trg_extraction_field_decisions_immutable
            ON extraction_field_decisions;
        DROP FUNCTION IF EXISTS extraction_decisions_immutable();
        DROP TRIGGER IF EXISTS trg_extraction_runs_no_delete ON extraction_runs;
        DROP FUNCTION IF EXISTS extraction_runs_no_delete();
        DROP TRIGGER IF EXISTS trg_extraction_runs_result_immutable ON extraction_runs;
        DROP FUNCTION IF EXISTS extraction_history_immutable();
        DROP TRIGGER IF EXISTS trg_set_updated_at_reminder_deliveries ON reminder_deliveries;
        DROP TRIGGER IF EXISTS trg_set_updated_at_extraction_runs ON extraction_runs;
        """
    )
    op.drop_index("ix_reminder_deliveries_directive", table_name="reminder_deliveries")
    op.drop_table("reminder_deliveries")
    op.drop_table("extraction_field_decisions")
    op.drop_index("ix_extraction_runs_case_created", table_name="extraction_runs")
    op.drop_table("extraction_runs")
