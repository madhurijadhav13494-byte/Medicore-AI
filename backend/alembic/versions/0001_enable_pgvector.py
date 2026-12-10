"""Enable pgvector extension

Revision ID: 0001_enable_pgvector
Revises:
Create Date: 2026-12-10 15:40:00.000000

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_enable_pgvector"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Ensure pgvector extension is enabled in PostgreSQL."""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    """Keep pgvector extension intact on downgrade to avoid breaking dependent objects."""
    pass
