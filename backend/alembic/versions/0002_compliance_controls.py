"""Add credential, authorization, lifecycle and compliance-history controls.

Revision ID: 0002_compliance_controls
Revises: 0001_initial
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0002_compliance_controls"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            incompatible_column text;
        BEGIN
            SELECT expected.table_name || '.' || expected.column_name
            INTO incompatible_column
            FROM (
                VALUES
                    ('users', 'id'),
                    ('cases', 'id'),
                    ('cases', 'uploaded_by'),
                    ('directives', 'id'),
                    ('directives', 'case_id'),
                    ('directives', 'verified_by'),
                    ('audit_logs', 'id'),
                    ('audit_logs', 'record_id'),
                    ('audit_logs', 'officer_id')
            ) AS expected(table_name, column_name)
            WHERE NOT EXISTS (
                SELECT 1
                FROM information_schema.columns AS actual
                WHERE actual.table_schema = current_schema()
                    AND actual.table_name = expected.table_name
                    AND actual.column_name = expected.column_name
                    AND actual.data_type = 'uuid'
            )
            LIMIT 1;
            IF incompatible_column IS NOT NULL THEN
                RAISE EXCEPTION
                    'Cannot apply compliance migration: %.% is missing or is not UUID; expected the 0001_initial schema',
                    split_part(incompatible_column, '.', 1),
                    split_part(incompatible_column, '.', 2);
            END IF;

            IF EXISTS (
                SELECT 1
                FROM users
                GROUP BY lower(email)
                HAVING count(*) > 1
            ) THEN
                RAISE EXCEPTION
                    'Cannot apply compliance migration: users contain duplicate email addresses ignoring case';
            END IF;
        END
        $$;
        """
    )
    op.create_index(
        "uq_users_email_lower",
        "users",
        [sa.text("lower(email)")],
        unique=True,
    )
    op.add_column("users", sa.Column("password_hash", sa.String(length=256), nullable=True))
    op.add_column("cases", sa.Column("department", sa.String(length=255), nullable=True))
    op.add_column("cases", sa.Column("pdf_sha256", sa.String(length=64), nullable=True))
    op.add_column(
        "cases",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column(
        "directives",
        sa.Column("extraction_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "directives",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column("directives", sa.Column("directive_type", sa.String(length=64), nullable=True))
    op.add_column(
        "directives",
        sa.Column("is_enforceable", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column("directives", sa.Column("legal_confidence", sa.Float(), nullable=True))
    op.add_column("directives", sa.Column("deadline_convention", sa.String(length=128), nullable=True))
    op.execute(
        """
        UPDATE cases AS c
        SET department = COALESCE(
            (SELECT u.department FROM users AS u WHERE u.id = c.uploaded_by),
            'Unassigned'
        )
        """
    )
    op.alter_column("cases", "department", nullable=False)
    op.create_index(
        "uq_cases_department_pdf_sha256",
        "cases",
        [sa.text("lower(department)"), "pdf_sha256"],
        unique=True,
    )
    op.create_check_constraint(
        "ck_cases_pdf_sha256_length",
        "cases",
        "pdf_sha256 IS NULL OR length(pdf_sha256) = 64",
    )

    op.execute("ALTER TYPE directive_status RENAME TO directive_status_old")
    op.execute(
        """
        CREATE TYPE directive_status AS ENUM (
            'pending_review', 'verified', 'in_progress', 'submitted_for_review',
            'complied', 'rejected', 'disputed', 'completed', 'overdue', 'contempt_risk'
        )
        """
    )
    op.execute(
        """
        INSERT INTO audit_logs (
            id, table_name, record_id, action, officer_id, officer_name, timestamp,
            old_value, new_value, created_at, updated_at
        )
        SELECT
            gen_random_uuid(), 'directives', d.id, 'status_changed', c.uploaded_by,
            u.name, now(),
            jsonb_build_object('status', d.status::text),
            jsonb_build_object(
                'status',
                CASE d.status::text
                    WHEN 'completed' THEN 'in_progress'
                    WHEN 'contempt_risk' THEN 'disputed'
                    ELSE 'verified'
                END,
                'reason', 'Legacy status normalized during compliance migration; prior value preserved'
            ),
            now(), now()
        FROM directives AS d
        JOIN cases AS c ON c.id = d.case_id
        JOIN users AS u ON u.id = c.uploaded_by
        WHERE d.status::text IN ('completed', 'overdue', 'contempt_risk')
        """
    )
    op.execute(
        """
        ALTER TABLE directives ALTER COLUMN status TYPE directive_status
        USING (
            CASE status::text
                WHEN 'completed' THEN 'in_progress'
                WHEN 'overdue' THEN 'verified'
                WHEN 'contempt_risk' THEN 'disputed'
                ELSE status::text
            END
        )::directive_status
        """
    )
    op.execute("DROP TYPE directive_status_old")

    op.execute("ALTER TYPE risk_level RENAME TO risk_level_old")
    op.execute(
        """
        CREATE TYPE risk_level AS ENUM (
            'overdue', 'critical', 'due_soon', 'watch', 'compliant', 'archived_unverified'
        )
        """
    )
    op.execute(
        """
        ALTER TABLE directives ALTER COLUMN risk_level TYPE risk_level
        USING (
            CASE risk_level::text
                WHEN 'archived' THEN 'archived_unverified'
                ELSE risk_level::text
            END
        )::risk_level
        """
    )
    op.execute("DROP TYPE risk_level_old")

    op.create_table(
        "evidence_submissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "directive_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("directives.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "submitted_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("media_type", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("directive_id", "sequence", name="uq_evidence_directive_sequence"),
        sa.CheckConstraint("size_bytes > 0", name="ck_evidence_size_positive"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_evidence_sha256_length"),
    )
    op.create_index("ix_evidence_submissions_directive_id", "evidence_submissions", ["directive_id"])

    op.create_table(
        "evidence_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "submission_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("evidence_submissions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "reviewer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=2000), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("submission_id", name="uq_evidence_decision_submission"),
        sa.CheckConstraint(
            "action IN ('approved', 'rejected', 'correction_requested')",
            name="ck_evidence_decision_action",
        ),
        sa.CheckConstraint("length(trim(reason)) >= 3", name="ck_evidence_decision_reason"),
    )
    op.create_index("ix_evidence_decisions_submission_id", "evidence_decisions", ["submission_id"])

    op.create_table(
        "deadline_amendments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "directive_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("directives.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("previous_deadline", sa.Date(), nullable=True),
        sa.Column("proposed_deadline", sa.Date(), nullable=True),
        sa.Column("change_type", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=1000), nullable=False),
        sa.Column("basis", sa.String(length=1000), nullable=False),
        sa.Column("reason", sa.String(length=2000), nullable=False),
        sa.Column(
            "proposed_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("proposed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "change_type IN ('source', 'amendment', 'extension', 'stay', 'correction')",
            name="ck_deadline_change_type",
        ),
        sa.CheckConstraint("length(trim(source)) >= 3", name="ck_deadline_source"),
        sa.CheckConstraint("length(trim(basis)) >= 3", name="ck_deadline_basis"),
        sa.CheckConstraint("length(trim(reason)) >= 3", name="ck_deadline_reason"),
    )
    op.create_index("ix_deadline_amendments_directive_id", "deadline_amendments", ["directive_id"])

    op.create_table(
        "deadline_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "amendment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("deadline_amendments.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "reviewer_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=2000), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("amendment_id", name="uq_deadline_decision_amendment"),
        sa.CheckConstraint("action IN ('approved', 'rejected')", name="ck_deadline_decision_action"),
        sa.CheckConstraint("length(trim(reason)) >= 3", name="ck_deadline_decision_reason"),
    )
    op.create_index("ix_deadline_decisions_amendment_id", "deadline_decisions", ["amendment_id"])

    op.execute(
        """
        CREATE OR REPLACE FUNCTION compliance_history_immutable()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'compliance history is append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    for table in (
        "evidence_submissions",
        "evidence_decisions",
        "deadline_amendments",
        "deadline_decisions",
    ):
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_immutable
            BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION compliance_history_immutable();
            """
        )


def downgrade() -> None:
    for table in (
        "evidence_submissions",
        "evidence_decisions",
        "deadline_amendments",
        "deadline_decisions",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_immutable ON {table}")
    op.execute("DROP FUNCTION IF EXISTS compliance_history_immutable()")

    op.drop_table("deadline_decisions")
    op.drop_table("deadline_amendments")
    op.drop_table("evidence_decisions")
    op.drop_table("evidence_submissions")

    op.execute("ALTER TABLE directives ALTER COLUMN status TYPE text USING status::text")
    op.execute("DROP TYPE directive_status")
    op.execute(
        """
        CREATE TYPE directive_status AS ENUM (
            'pending_review', 'verified', 'in_progress', 'completed', 'overdue', 'contempt_risk'
        )
        """
    )
    op.execute(
        """
        ALTER TABLE directives ALTER COLUMN status TYPE directive_status
        USING (
            CASE status
                WHEN 'complied' THEN 'completed'
                WHEN 'submitted_for_review' THEN 'in_progress'
                WHEN 'rejected' THEN 'in_progress'
                WHEN 'disputed' THEN 'in_progress'
                ELSE status
            END
        )::directive_status
        """
    )
    op.execute("ALTER TABLE directives ALTER COLUMN risk_level TYPE text USING risk_level::text")
    op.execute("DROP TYPE risk_level")
    op.execute(
        "CREATE TYPE risk_level AS ENUM ('overdue', 'critical', 'due_soon', 'watch', 'compliant')"
    )
    op.execute(
        """
        ALTER TABLE directives ALTER COLUMN risk_level TYPE risk_level
        USING (CASE risk_level WHEN 'archived_unverified' THEN 'watch' ELSE risk_level END)::risk_level
        """
    )

    op.drop_column("directives", "version")
    op.drop_column("directives", "deadline_convention")
    op.drop_column("directives", "legal_confidence")
    op.drop_column("directives", "is_enforceable")
    op.drop_column("directives", "directive_type")
    op.drop_column("directives", "extraction_snapshot")
    op.drop_constraint("ck_cases_pdf_sha256_length", "cases", type_="check")
    op.drop_index("uq_cases_department_pdf_sha256", table_name="cases")
    op.drop_column("cases", "pdf_sha256")
    op.drop_column("cases", "version")
    op.drop_column("cases", "department")
    op.drop_column("users", "password_hash")
    op.drop_index("uq_users_email_lower", table_name="users")
