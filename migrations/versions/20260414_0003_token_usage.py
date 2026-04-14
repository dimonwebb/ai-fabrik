"""add token usage counters"""

from alembic import op


revision = "20260414_0003"
down_revision = "20260414_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS prompt_tokens INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS completion_tokens INTEGER NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS total_tokens INTEGER NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE agent_runs DROP COLUMN IF EXISTS total_tokens")
    op.execute("ALTER TABLE agent_runs DROP COLUMN IF EXISTS completion_tokens")
    op.execute("ALTER TABLE agent_runs DROP COLUMN IF EXISTS prompt_tokens")
