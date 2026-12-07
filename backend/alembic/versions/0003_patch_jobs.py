"""Incident-driven code patch jobs."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    # 0001 builds from live metadata, so a fresh install already has this table.
    if "patch_jobs" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "patch_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("incident_id", sa.Integer(), sa.ForeignKey("incidents.id"), nullable=False),
        sa.Column("service", sa.String(128), nullable=False),
        sa.Column("signature", sa.String(64), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("branch", sa.String(200), nullable=False, server_default=""),
        sa.Column("pr_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("files", sa.JSON(), nullable=False),
        sa.Column("diff", sa.Text(), nullable=False, server_default=""),
        sa.Column("test_output", sa.Text(), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("incident_id"),
    )
    op.create_index("ix_patch_jobs_service", "patch_jobs", ["service"])
    op.create_index("ix_patch_jobs_signature", "patch_jobs", ["signature"])


def downgrade():
    op.drop_index("ix_patch_jobs_signature", table_name="patch_jobs")
    op.drop_index("ix_patch_jobs_service", table_name="patch_jobs")
    op.drop_table("patch_jobs")
