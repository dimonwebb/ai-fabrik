"""add documents, questions, artifacts, self mode"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "20260414_0002"
down_revision = "20260414_0001"
branch_labels = None
depends_on = None


def _has_table(insp, table_name: str) -> bool:
    return table_name in insp.get_table_names(schema="public")


def _has_column(insp, table_name: str, column_name: str) -> bool:
    if not _has_table(insp, table_name):
        return False
    return any(col["name"] == column_name for col in insp.get_columns(table_name, schema="public"))


def _has_index(insp, table_name: str, index_name: str) -> bool:
    if not _has_table(insp, table_name):
        return False
    return any(idx["name"] == index_name for idx in insp.get_indexes(table_name, schema="public"))


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)

    if not _has_column(insp, "agent_runs", "self_mode"):
        op.add_column("agent_runs", sa.Column("self_mode", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    if not _has_column(insp, "agent_runs", "workspace_path"):
        op.add_column("agent_runs", sa.Column("workspace_path", sa.Text(), nullable=True))

    if not _has_column(insp, "worker_reports", "file_changes"):
        op.add_column("worker_reports", sa.Column("file_changes", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")))
    if not _has_column(insp, "worker_reports", "commands"):
        op.add_column("worker_reports", sa.Column("commands", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")))

    insp = inspect(bind)

    if not _has_table(insp, "run_documents"):
        op.create_table(
            "run_documents",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("run_id", sa.String(length=36), sa.ForeignKey("agent_runs.id"), nullable=False),
            sa.Column("filename", sa.String(length=255), nullable=False),
            sa.Column("content_type", sa.String(length=255), nullable=True),
            sa.Column("storage_path", sa.Text(), nullable=False),
            sa.Column("extracted_text", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    insp = inspect(bind)
    if _has_table(insp, "run_documents") and not _has_index(insp, "run_documents", "ix_run_documents_run_id"):
        op.create_index("ix_run_documents_run_id", "run_documents", ["run_id"])

    insp = inspect(bind)
    if not _has_table(insp, "run_questions"):
        op.create_table(
            "run_questions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("run_id", sa.String(length=36), sa.ForeignKey("agent_runs.id"), nullable=False),
            sa.Column("question_id", sa.String(length=64), nullable=False),
            sa.Column("question_text", sa.Text(), nullable=False),
            sa.Column("rationale", sa.Text(), nullable=True),
            sa.Column("answer_text", sa.Text(), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("answered_at", sa.DateTime(), nullable=True),
        )
    insp = inspect(bind)
    if _has_table(insp, "run_questions") and not _has_index(insp, "run_questions", "ix_run_questions_run_id"):
        op.create_index("ix_run_questions_run_id", "run_questions", ["run_id"])

    insp = inspect(bind)
    if not _has_table(insp, "run_artifacts"):
        op.create_table(
            "run_artifacts",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("run_id", sa.String(length=36), sa.ForeignKey("agent_runs.id"), nullable=False),
            sa.Column("artifact_type", sa.String(length=64), nullable=False),
            sa.Column("path", sa.Text(), nullable=True),
            sa.Column("payload", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
    insp = inspect(bind)
    if _has_table(insp, "run_artifacts") and not _has_index(insp, "run_artifacts", "ix_run_artifacts_run_id"):
        op.create_index("ix_run_artifacts_run_id", "run_artifacts", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_run_artifacts_run_id", table_name="run_artifacts")
    op.drop_table("run_artifacts")

    op.drop_index("ix_run_questions_run_id", table_name="run_questions")
    op.drop_table("run_questions")

    op.drop_index("ix_run_documents_run_id", table_name="run_documents")
    op.drop_table("run_documents")

    op.drop_column("worker_reports", "commands")
    op.drop_column("worker_reports", "file_changes")

    op.drop_column("agent_runs", "workspace_path")
    op.drop_column("agent_runs", "self_mode")
