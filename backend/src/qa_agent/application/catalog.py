from sqlalchemy import func, select

from qa_agent.application.common import ProjectAccess, require_version
from qa_agent.domain.catalog import EDITORS, REVIEWERS, ReviewState
from qa_agent.domain.errors import conflict, missing
from qa_agent.persistence.models import (
    Case,
    Feature,
    Review,
    Revision,
    Suite,
    SuiteCase,
    TestStep,
    now,
)
from qa_agent.persistence.requirement_models import Criterion, CriterionLink, GenerationWorkflow


class Catalog:
    def __init__(self, scope: ProjectAccess):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id

    def create_group(self, model, key, name):
        self.scope.require(EDITORS, write=True)
        if self.db.scalar(select(model.id).where(model.project_id == self.pid, model.key == key)):
            raise conflict("duplicate_key", "This key already exists in the project.")
        group = model(project_id=self.pid, key=key, name=name)
        self.db.add(group)
        self.db.flush()
        self.scope.audit(f"{model.__tablename__}.created", group.id)
        return group

    def edit_group(self, model, resource_id, data, version):
        self.scope.require(EDITORS, write=True)
        group = self.scope.get(model, resource_id)
        require_version(group, version)
        if data.name is not None:
            group.name = data.name
        if data.archived is not None:
            group.archived_at = now() if data.archived else None
        group.edit_version += 1
        self.scope.audit(f"{model.__tablename__}.updated", group.id)
        return group

    def latest(self, case_id):
        return self.db.scalar(
            select(Revision)
            .where(
                Revision.project_id == self.pid,
                Revision.case_id == case_id,
            )
            .order_by(Revision.revision_number.desc())
            .limit(1)
        )

    def list_cases(
        self, *, suite_id=None, feature_id=None, priority=None, review_state=None, archived=False
    ):
        latest_number = (
            select(func.max(Revision.revision_number))
            .where(Revision.project_id == self.pid, Revision.case_id == Case.id)
            .correlate(Case)
            .scalar_subquery()
        )
        query = (
            select(Case)
            .join(
                Revision,
                (
                    (Revision.project_id == Case.project_id)
                    & (Revision.case_id == Case.id)
                    & (Revision.revision_number == latest_number)
                ),
            )
            .where(Case.project_id == self.pid)
        )
        query = query.where(
            Case.archived_at.is_not(None) if archived else Case.archived_at.is_(None)
        )
        if feature_id is not None:
            self.scope.get(Feature, feature_id)
            query = query.where(Revision.feature_id == feature_id)
        if suite_id is not None:
            self.scope.get(Suite, suite_id)
            query = query.join(SuiteCase, SuiteCase.case_id == Case.id).where(
                SuiteCase.project_id == self.pid,
                SuiteCase.suite_id == suite_id,
            )
        if priority is not None:
            query = query.where(Revision.priority == priority)
        if review_state is not None:
            query = query.outerjoin(Review, Review.case_revision_id == Revision.id).where(
                Review.state.is_(None) if review_state == "draft" else Review.state == review_state,
            )
        return query

    def case_by_key(self, key):
        return self.db.scalar(select(Case).where(Case.project_id == self.pid, Case.key == key))

    def save_case(
        self,
        key,
        feature_id,
        content,
        *,
        origin="manual",
        existing=None,
        criterion_ids=None,
        provenance=None,
    ):
        feature = self.scope.get(Feature, feature_id)
        if feature.archived_at is not None:
            raise conflict("feature_archived", "Select an active feature.")
        case = existing
        previous = None
        if case is None:
            if self.case_by_key(key) is not None:
                raise conflict("duplicate_key", "This case key already exists in the project.")
            case = Case(project_id=self.pid, key=key)
            self.db.add(case)
            self.db.flush()
            number = 1
        else:
            if case.archived_at is not None:
                raise conflict("case_archived", "Restore the case before adding a revision.")
            previous = self.latest(case.id)
            number = previous.revision_number + 1
            case.edit_version += 1
        if provenance is None and previous is not None:
            provenance = {
                "generation_workflow_id": previous.generation_workflow_id,
                "source_requirement_revision_id": previous.source_requirement_revision_id,
                "source_quote": previous.source_quote,
            }
        selected_criteria = (
            criterion_ids if criterion_ids is not None else getattr(content, "criterion_ids", None)
        )
        if selected_criteria is None:
            selected_criteria = self.criterion_ids(previous.id) if previous else []
        if len(set(selected_criteria)) != len(selected_criteria):
            raise conflict("duplicate_criterion", "Include each criterion once.")
        for criterion_id in selected_criteria:
            self.scope.get(Criterion, criterion_id)
        revision = Revision(
            project_id=self.pid,
            case_id=case.id,
            feature_id=feature_id,
            revision_number=number,
            author_id=self.scope.user_id,
            origin=origin,
            **(provenance or {}),
            **content.model_dump(
                mode="json", exclude={"steps", "feature_id", "key", "criterion_ids"}
            ),
        )
        self.db.add(revision)
        self.db.flush()
        self.db.add_all(
            [
                CriterionLink(
                    project_id=self.pid, criterion_id=criterion_id, case_revision_id=revision.id
                )
                for criterion_id in selected_criteria
            ]
        )
        for position, step in enumerate(content.steps, 1):
            self.db.add(
                TestStep(
                    project_id=self.pid,
                    case_revision_id=revision.id,
                    position=position,
                    **step.model_dump(),
                )
            )
        self.scope.audit(
            "case.revision_created", case.id, revision_id=str(revision.id), origin=origin
        )
        return case, revision

    def archive(self, case_id, archived, version):
        self.scope.require(EDITORS, write=True)
        case = self.scope.get(Case, case_id)
        require_version(case, version)
        case.archived_at = now() if archived else None
        case.edit_version += 1
        self.scope.audit("case.archive_changed", case.id, archived=archived)
        return case

    def membership(self, suite_id, case_id, add):
        self.scope.require(EDITORS, write=True)
        suite = self.scope.get(Suite, suite_id)
        case = self.scope.get(Case, case_id)
        existing = self.db.scalar(
            select(SuiteCase).where(
                SuiteCase.project_id == self.pid,
                SuiteCase.suite_id == suite_id,
                SuiteCase.case_id == case_id,
            )
        )
        if add:
            if suite.archived_at is not None or case.archived_at is not None:
                raise conflict("archived_resource", "Select an active suite and case.")
            if existing is None:
                self.db.add(SuiteCase(project_id=self.pid, suite_id=suite_id, case_id=case_id))
                self.scope.audit("suite.case_assigned", suite_id, case_id=str(case_id))
        elif existing is not None:
            self.db.delete(existing)
            self.scope.audit("suite.case_removed", suite_id, case_id=str(case_id))

    def request_review(self, revision_id):
        self.scope.require(EDITORS, write=True)
        revision = self.scope.get(Revision, revision_id)
        case = self.scope.get(Case, revision.case_id)
        if case.archived_at is not None or self.latest(case.id).id != revision.id:
            raise conflict(
                "revision_ineligible", "Only the latest active revision can enter review."
            )
        if self.db.scalar(select(Review.id).where(Review.case_revision_id == revision_id)):
            raise conflict("review_exists", "A review already exists for this revision.")
        review = Review(
            project_id=self.pid,
            case_revision_id=revision_id,
            requested_by=self.scope.user_id,
        )
        self.db.add(review)
        self.db.flush()
        case.edit_version += 1
        self.scope.audit("review.requested", review.id, case_revision_id=str(revision_id))
        return review

    def decide_review(self, review_id, decision, rationale, version):
        self.scope.require(REVIEWERS, write=True)
        review = self.scope.get(Review, review_id)
        require_version(review, version)
        if review.state != ReviewState.PENDING:
            raise conflict("review_terminal", "This review already has a decision.")
        revision = self.scope.get(Revision, review.case_revision_id)
        case = self.scope.get(Case, revision.case_id)
        if decision == "approve" and (
            case.archived_at is not None or self.latest(case.id).id != revision.id
        ):
            raise conflict(
                "revision_ineligible", "Only the latest active revision can be approved."
            )
        review.state = ReviewState.APPROVED if decision == "approve" else ReviewState.REJECTED
        review.decided_by = self.scope.user_id
        review.decided_at = now()
        review.rationale = rationale
        review.edit_version += 1
        case.edit_version += 1
        self.scope.audit("review.decided", review.id, decision=decision)
        if revision.generation_workflow_id:
            self._finish_generation_review(revision.generation_workflow_id)
        return review

    def _finish_generation_review(self, workflow_id):
        workflow = self.scope.get(GenerationWorkflow, workflow_id)
        if workflow.state != "awaiting_review":
            return
        revisions = self.db.scalars(
            select(Revision)
            .where(
                Revision.project_id == self.pid,
                Revision.generation_workflow_id == workflow_id,
            )
            .order_by(Revision.case_id, Revision.revision_number.desc())
        ).all()
        latest = {}
        for item in revisions:
            latest.setdefault(item.case_id, item.id)
        reviewed = self.db.scalars(
            select(Review.case_revision_id).where(
                Review.project_id == self.pid,
                Review.case_revision_id.in_(latest.values()),
                Review.state.in_([ReviewState.APPROVED, ReviewState.REJECTED]),
            )
        ).all()
        if latest and len(reviewed) == len(latest):
            workflow.state, workflow.pause_id = "completed", None
            self.scope.audit("generation.review_completed", workflow_id)

    def criterion_ids(self, revision_id):
        return self.db.scalars(
            select(CriterionLink.criterion_id)
            .where(
                CriterionLink.project_id == self.pid,
                CriterionLink.case_revision_id == revision_id,
            )
            .order_by(CriterionLink.criterion_id)
        ).all()

    def case_summary(self, case):
        latest = self.latest(case.id)
        approved = self.db.scalar(
            select(Revision.id)
            .join(
                Review,
                Review.case_revision_id == Revision.id,
            )
            .where(
                Revision.project_id == self.pid,
                Revision.case_id == case.id,
                Review.state == ReviewState.APPROVED,
            )
            .order_by(Revision.revision_number.desc())
            .limit(1)
        )
        state = self.db.scalar(select(Review.state).where(Review.case_revision_id == latest.id))
        return {
            "id": case.id,
            "key": case.key,
            "project_id": case.project_id,
            "latest_revision_id": latest.id,
            "approved_revision_id": approved,
            "archived": case.archived_at is not None,
            "description": latest.description,
            "priority": latest.priority,
            "category": latest.category,
            "feature_id": latest.feature_id,
            "review_state": state or "draft",
        }

    def revision(self, case_id, revision_id):
        revision = self.scope.get(Revision, revision_id)
        if revision.case_id != case_id:
            raise missing()
        steps = self.db.scalars(
            select(TestStep)
            .where(
                TestStep.project_id == self.pid,
                TestStep.case_revision_id == revision.id,
            )
            .order_by(TestStep.position)
        ).all()
        return {
            "id": revision.id,
            "case_id": revision.case_id,
            "feature_id": revision.feature_id,
            "revision_number": revision.revision_number,
            "description": revision.description,
            "preconditions": revision.preconditions,
            "expected_result": revision.expected_result,
            "priority": revision.priority,
            "category": revision.category,
            "origin": revision.origin,
            "criterion_ids": self.criterion_ids(revision.id),
            "generation_workflow_id": revision.generation_workflow_id,
            "source_requirement_revision_id": revision.source_requirement_revision_id,
            "source_quote": revision.source_quote,
            "author_id": revision.author_id,
            "created_at": revision.created_at,
            "steps": [
                {
                    "position": step.position,
                    "instruction": step.instruction,
                    "expected_result": step.expected_result,
                }
                for step in steps
            ],
        }
