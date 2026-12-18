"""add requirements generation and coverage

Revision: 0003_requirements
Parent: 0002_execution
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_requirements"
down_revision = "0002_execution"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_run_item_run_scope", "run_items", ["project_id", "run_id", "id"]
    )
    op.drop_constraint("ck_revision_origin", "test_case_revisions", type_="check")
    op.create_check_constraint(
        "ck_revision_origin",
        "test_case_revisions",
        "origin IN ('manual', 'import', 'generated')",
    )
    op.create_table(
        "requirements",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("edit_version", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_requirement_scope"),
        sa.UniqueConstraint("project_id", "key", name="uq_requirement_key"),
    )
    op.create_table(
        "requirement_revisions",
        sa.Column("requirement_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("revision_number > 0", name="ck_requirement_revision_number"),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "requirement_id"],
            ["requirements.project_id", "requirements.id"],
            name="fk_requirement_revision_requirement",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_requirement_revision_scope"),
        sa.UniqueConstraint(
            "requirement_id", "revision_number", name="uq_requirement_revision_number"
        ),
    )
    op.create_table(
        "acceptance_criteria",
        sa.Column("requirement_revision_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "requirement_revision_id"],
            ["requirement_revisions.project_id", "requirement_revisions.id"],
            name="fk_criterion_requirement_revision",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_criterion_scope"),
        sa.UniqueConstraint("requirement_revision_id", "key", name="uq_requirement_criterion_key"),
    )
    op.create_table(
        "workflow_instances",
        sa.Column("requirement_revision_id", sa.Uuid(), nullable=False),
        sa.Column("feature_id", sa.Uuid(), nullable=False),
        sa.Column("suite_id", sa.Uuid(), nullable=True),
        sa.Column("initiated_by", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("pause_id", sa.Uuid(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("model_id", sa.String(length=128), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('queued','running','awaiting_clarification','awaiting_review','completed','cancelled','failed')",
            name="ck_generation_state",
        ),
        sa.ForeignKeyConstraint(
            ["initiated_by"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "feature_id"],
            ["features.project_id", "features.id"],
            name="fk_generation_feature",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "requirement_revision_id"],
            ["requirement_revisions.project_id", "requirement_revisions.id"],
            name="fk_generation_requirement",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "suite_id"],
            ["suites.project_id", "suites.id"],
            name="fk_generation_suite",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "id", name="uq_generation_scope"),
    )
    op.create_table(
        "generation_jobs",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("requirement_revision_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('queued','running','finished')", name="ck_generation_job_state"
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "requirement_revision_id"],
            ["requirement_revisions.project_id", "requirement_revisions.id"],
            name="fk_generation_job_requirement",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "workflow_id"],
            ["workflow_instances.project_id", "workflow_instances.id"],
            name="fk_generation_job_workflow",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workflow_id", "requirement_revision_id", name="uq_workflow_job_revision"
        ),
    )
    op.create_index(
        "ix_generation_job_claim", "generation_jobs", ["state", "lease_expires_at"], unique=False
    )
    op.create_table(
        "requirement_analyses",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("requirement_revision_id", sa.Uuid(), nullable=False),
        sa.Column(
            "assessment",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "requirement_revision_id"],
            ["requirement_revisions.project_id", "requirement_revisions.id"],
            name="fk_requirement_analysis_revision",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "workflow_id"],
            ["workflow_instances.project_id", "workflow_instances.id"],
            name="fk_requirement_analysis_workflow",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workflow_id", "requirement_revision_id", name="uq_workflow_analysis_revision"
        ),
    )
    op.create_table(
        "run_coverage_baseline",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("criterion_id", sa.Uuid(), nullable=False),
        sa.Column("design_covered", sa.Boolean(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "criterion_id"],
            ["acceptance_criteria.project_id", "acceptance_criteria.id"],
            name="fk_baseline_criterion",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id"], ["runs.project_id", "runs.id"], name="fk_baseline_run"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "run_id", "criterion_id", name="uq_run_criterion_scope"),
    )
    op.create_table(
        "criterion_case_links",
        sa.Column("criterion_id", sa.Uuid(), nullable=False),
        sa.Column("case_revision_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "case_revision_id"],
            ["test_case_revisions.project_id", "test_case_revisions.id"],
            name="fk_link_case_revision",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "criterion_id"],
            ["acceptance_criteria.project_id", "acceptance_criteria.id"],
            name="fk_link_criterion",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("criterion_id", "case_revision_id", name="uq_criterion_case_link"),
    )
    op.create_index(
        "ix_criterion_links_case_revision",
        "criterion_case_links",
        ["case_revision_id"],
        unique=False,
    )
    op.create_table(
        "run_item_criteria",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("run_item_id", sa.Uuid(), nullable=False),
        sa.Column("criterion_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id", "criterion_id"],
            [
                "run_coverage_baseline.project_id",
                "run_coverage_baseline.run_id",
                "run_coverage_baseline.criterion_id",
            ],
            name="fk_item_criterion_baseline",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "run_id", "run_item_id"],
            ["run_items.project_id", "run_items.run_id", "run_items.id"],
            name="fk_item_criterion_item",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_item_id", "criterion_id", name="uq_run_item_criterion"),
    )
    op.add_column(
        "test_case_revisions", sa.Column("generation_workflow_id", sa.Uuid(), nullable=True)
    )
    op.add_column(
        "test_case_revisions", sa.Column("source_requirement_revision_id", sa.Uuid(), nullable=True)
    )
    op.add_column("test_case_revisions", sa.Column("source_quote", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_revision_source_requirement",
        "test_case_revisions",
        "requirement_revisions",
        ["project_id", "source_requirement_revision_id"],
        ["project_id", "id"],
    )
    op.create_foreign_key(
        "fk_revision_generation",
        "test_case_revisions",
        "workflow_instances",
        ["project_id", "generation_workflow_id"],
        ["project_id", "id"],
    )


def downgrade():
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM test_case_revisions WHERE origin = 'generated') THEN
                RAISE EXCEPTION 'Export and resolve generated revisions before downgrading.';
            END IF;
        END $$;
    """)
    op.drop_constraint("ck_revision_origin", "test_case_revisions", type_="check")
    op.create_check_constraint(
        "ck_revision_origin",
        "test_case_revisions",
        "origin IN ('manual', 'import')",
    )
    op.drop_constraint("fk_revision_generation", "test_case_revisions", type_="foreignkey")
    op.drop_constraint("fk_revision_source_requirement", "test_case_revisions", type_="foreignkey")
    op.drop_column("test_case_revisions", "source_quote")
    op.drop_column("test_case_revisions", "source_requirement_revision_id")
    op.drop_column("test_case_revisions", "generation_workflow_id")
    op.drop_table("run_item_criteria")
    op.drop_constraint("uq_run_item_run_scope", "run_items", type_="unique")
    op.drop_index("ix_criterion_links_case_revision", table_name="criterion_case_links")
    op.drop_table("criterion_case_links")
    op.drop_table("run_coverage_baseline")
    op.drop_table("requirement_analyses")
    op.drop_index("ix_generation_job_claim", table_name="generation_jobs")
    op.drop_table("generation_jobs")
    op.drop_table("workflow_instances")
    op.drop_table("acceptance_criteria")
    op.drop_table("requirement_revisions")
    op.drop_table("requirements")
