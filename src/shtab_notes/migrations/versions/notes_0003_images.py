"""Store images separately from Markdown."""

import sqlalchemy as sa
from alembic import op

revision = "notes_0003"
down_revision = "notes_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notes_images",
        sa.Column(
            "note_id",
            sa.Uuid(),
            sa.ForeignKey("notes_entries.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("notes_images")
