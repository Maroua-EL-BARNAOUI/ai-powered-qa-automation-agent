"""add approved browser execution

Revision: 0002_execution
Parent: 0001_catalog
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_execution"
down_revision = "0001_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_revision_case_scope", "test_case_revisions", ["project_id", "case_id", "id"]
    )
    op.create_table(
        "environments",
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("edit_version", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_environment_scope"),
        sa.UniqueConstraint("project_id", "slug", name="uq_environment_slug"),
    )
    op.create_table(
        "environment_revisions",
        sa.Column("environment_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("target", sa.String(length=32), nullable=False),
        sa.Column("origin", sa.String(length=128), nullable=False),
        sa.Column("browser", sa.String(length=16), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("revision_number > 0", name="ck_env_revision_number"),
        sa.ForeignKeyConstraint(
            ["project_id", "environment_id"],
            ["environments.project_id", "environments.id"],
            name="fk_env_revision_environment",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("environment_id", "revision_number", name="uq_env_revision_number"),
        sa.UniqueConstraint("project_id", "id", name="uq_env_revision_scope"),
    )
    op.create_table(
        "automation_bindings",
        sa.Column("case_revision_id", sa.Uuid(), nullable=False),
        sa.Column("binding_version", sa.Integer(), nullable=False),
        sa.Column("creator_id", sa.Uuid(), nullable=False),
        sa.Column(
            "spec",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("binding_version > 0", name="ck_binding_version"),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "case_revision_id"],
            ["test_case_revisions.project_id", "test_case_revisions.id"],
            name="fk_binding_revision",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_revision_id", "binding_version", name="uq_binding_version"),
        sa.UniqueConstraint(
            "project_id", "case_revision_id", "id", name="uq_binding_revision_scope"
        ),
        sa.UniqueConstraint("project_id", "id", name="uq_binding_scope"),
    )
    op.create_table(
        "runs",
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("environment_revision_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'completed', 'cancelled', 'interrupted')",
            name="ck_run_state",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "environment_revision_id"],
            ["environment_revisions.project_id", "environment_revisions.id"],
            name="fk_run_environment_revision",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_run_scope"),
    )
    op.create_index("ix_runs_project_state", "runs", ["project_id", "state", "id"], unique=False)
    op.create_table(
        "jobs",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("lease_generation", sa.Integer(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('queued', 'running', 'finished')", name="ck_run_job_state"),
        sa.CheckConstraint("lease_generation >= 0", name="ck_job_generation"),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], name="fk_job_run"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_run_job"),
    )
    op.create_index("ix_jobs_state_lease", "jobs", ["state", "lease_expires_at"], unique=False)
    op.create_table(
        "run_items",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("case_revision_id", sa.Uuid(), nullable=False),
        sa.Column("binding_id", sa.Uuid(), nullable=False),
        sa.Column("priority", sa.String(length=12), nullable=False),
        sa.Column("disposition", sa.String(length=16), nullable=True),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "disposition IN ('skipped', 'cancelled')", name="ck_run_item_disposition"
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "case_id", "case_revision_id"],
            [
                "test_case_revisions.project_id",
                "test_case_revisions.case_id",
                "test_case_revisions.id",
            ],
            name="fk_run_item_case_revision",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "case_revision_id", "binding_id"],
            [
                "automation_bindings.project_id",
                "automation_bindings.case_revision_id",
                "automation_bindings.id",
            ],
            name="fk_run_item_binding",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], name="fk_run_item_run"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_run_item_scope"),
        sa.UniqueConstraint("run_id", "case_id", name="uq_run_case"),
    )
    op.create_table(
        "attempts",
        sa.Column("run_item_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column(
            "capture_errors",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('running', 'passed', 'failed', 'errored', 'incomplete')",
            name="ck_attempt_state",
        ),
        sa.CheckConstraint("attempt_number > 0 AND duration_ms >= 0", name="ck_attempt_time"),
        sa.ForeignKeyConstraint(
            ["project_id", "run_item_id"],
            ["run_items.project_id", "run_items.id"],
            name="fk_attempt_run_item",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_attempt_scope"),
        sa.UniqueConstraint("run_item_id", "attempt_number", name="uq_attempt_number"),
    )
    op.create_table(
        "artifacts",
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("storage_key", sa.String(length=64), nullable=False),
        sa.Column("media_type", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("byte_size > 0", name="ck_artifact_size"),
        sa.ForeignKeyConstraint(
            ["project_id", "attempt_id"],
            ["attempts.project_id", "attempts.id"],
            name="fk_artifact_attempt",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attempt_id", "kind", name="uq_attempt_artifact_kind"),
        sa.UniqueConstraint("storage_key"),
    )
    op.create_table(
        "step_results",
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('passed', 'failed', 'errored')", name="ck_step_result_state"
        ),
        sa.CheckConstraint("position > 0 AND duration_ms >= 0", name="ck_step_result_time"),
        sa.ForeignKeyConstraint(
            ["project_id", "attempt_id"],
            ["attempts.project_id", "attempts.id"],
            name="fk_step_result_attempt",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attempt_id", "position", name="uq_step_result_position"),
    )
    op.add_column("reviews", sa.Column("automation_binding_id", sa.Uuid(), nullable=True))
    op.alter_column("reviews", "case_revision_id", existing_type=sa.UUID(), nullable=True)
    op.create_unique_constraint("uq_review_binding", "reviews", ["automation_binding_id"])
    op.create_foreign_key(
        "fk_review_binding",
        "reviews",
        "automation_bindings",
        ["project_id", "automation_binding_id"],
        ["project_id", "id"],
    )
    op.create_check_constraint(
        "ck_review_single_target",
        "reviews",
        "(case_revision_id IS NULL) <> (automation_binding_id IS NULL)",
    )


def downgrade():
    op.drop_constraint("ck_review_single_target", "reviews", type_="check")
    op.drop_constraint("fk_review_binding", "reviews", type_="foreignkey")
    op.drop_constraint("uq_review_binding", "reviews", type_="unique")
    op.execute(sa.text("DELETE FROM reviews WHERE automation_binding_id IS NOT NULL"))
    op.alter_column("reviews", "case_revision_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("reviews", "automation_binding_id")
    op.drop_table("step_results")
    op.drop_table("artifacts")
    op.drop_table("attempts")
    op.drop_table("run_items")
    op.drop_constraint("uq_revision_case_scope", "test_case_revisions", type_="unique")
    op.drop_index("ix_jobs_state_lease", table_name="jobs")
    op.drop_table("jobs")
    op.drop_index("ix_runs_project_state", table_name="runs")
    op.drop_table("runs")
    op.drop_table("automation_bindings")
    op.drop_table("environment_revisions")
    op.drop_table("environments")
