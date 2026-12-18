from sqlalchemy import func, select

from qa_agent.application.common import ProjectAccess
from qa_agent.domain.catalog import ReviewState
from qa_agent.domain.errors import conflict
from qa_agent.persistence.execution_models import RunCriterion, RunItemCriterion
from qa_agent.persistence.models import Case, Review, Revision
from qa_agent.persistence.requirement_models import Criterion, CriterionLink, RequirementRevision


class RunCoverage:
    def __init__(self, scope: ProjectAccess):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id

    def snapshot(self, run_id, revision_ids, items):
        if not revision_ids:
            return
        selected = [
            self.scope.get(RequirementRevision, revision_id) for revision_id in revision_ids
        ]
        if len({revision.requirement_id for revision in selected}) != len(selected):
            raise conflict("duplicate_requirement", "Select one scope revision per requirement.")
        criterion_ids = set(
            self.db.scalars(
                select(Criterion.id).where(
                    Criterion.project_id == self.pid,
                    Criterion.requirement_revision_id.in_(revision_ids),
                )
            )
        )
        if not criterion_ids:
            return

        approved = (
            select(
                Revision.case_id,
                func.max(Revision.revision_number).label("version"),
            )
            .join(Review, Review.case_revision_id == Revision.id)
            .join(Case, Case.id == Revision.case_id)
            .where(
                Revision.project_id == self.pid,
                Review.state == ReviewState.APPROVED,
                Case.archived_at.is_(None),
            )
            .group_by(Revision.case_id)
            .subquery()
        )
        covered = set(
            self.db.scalars(
                select(CriterionLink.criterion_id)
                .join(
                    Revision,
                    Revision.id == CriterionLink.case_revision_id,
                )
                .join(
                    approved,
                    (approved.c.case_id == Revision.case_id)
                    & (approved.c.version == Revision.revision_number),
                )
                .where(
                    CriterionLink.project_id == self.pid,
                    CriterionLink.criterion_id.in_(criterion_ids),
                )
            )
        )
        self.db.add_all(
            [
                RunCriterion(
                    project_id=self.pid,
                    run_id=run_id,
                    criterion_id=criterion_id,
                    design_covered=criterion_id in covered,
                )
                for criterion_id in sorted(criterion_ids)
            ]
        )
        self.db.flush()

        by_revision = {item.case_revision_id: item.id for item in items}
        links = self.db.scalars(
            select(CriterionLink).where(
                CriterionLink.project_id == self.pid,
                CriterionLink.criterion_id.in_(criterion_ids),
                CriterionLink.case_revision_id.in_(by_revision.keys()),
            )
        )
        self.db.add_all(
            [
                RunItemCriterion(
                    project_id=self.pid,
                    run_id=run_id,
                    run_item_id=by_revision[link.case_revision_id],
                    criterion_id=link.criterion_id,
                )
                for link in links
            ]
        )

    def metrics(self, run_id, items_with_verdict):
        criteria = self.db.scalars(
            select(RunCriterion).where(
                RunCriterion.project_id == self.pid,
                RunCriterion.run_id == run_id,
            )
        ).all()
        total = len(criteria)
        design = sum(item.design_covered for item in criteria)
        exercised = 0
        if items_with_verdict:
            exercised = self.db.scalar(
                select(func.count(func.distinct(RunItemCriterion.criterion_id))).where(
                    RunItemCriterion.project_id == self.pid,
                    RunItemCriterion.run_id == run_id,
                    RunItemCriterion.run_item_id.in_(items_with_verdict),
                )
            )
        return {
            "coverage_scope_size": total,
            "design_covered_count": design,
            "exercised_criteria_count": exercised,
            "required_coverage": design / total if total else None,
            "exercised_coverage": exercised / total if total else None,
        }
