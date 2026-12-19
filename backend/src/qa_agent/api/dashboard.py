from fastapi import APIRouter
from sqlalchemy import func, select

from qa_agent.api.dependencies import Scope
from qa_agent.api.execution import run_out
from qa_agent.application.execution import Execution
from qa_agent.domain.catalog import ReviewState
from qa_agent.persistence.execution_models import Run
from qa_agent.persistence.models import Case, Review, Revision

router = APIRouter(prefix="/projects/{project_id}", tags=["Dashboard"])


@router.get("/dashboard")
def overview(scope: Scope):
    role = scope.require()
    db = scope.db
    project_id = scope.project_id
    active = db.scalar(
        select(func.count(Case.id)).where(
            Case.project_id == project_id,
            Case.archived_at.is_(None),
        )
    )
    approved = db.scalar(
        select(func.count(func.distinct(Case.id)))
        .join(
            Revision,
            Revision.case_id == Case.id,
        )
        .join(Review, Review.case_revision_id == Revision.id)
        .where(
            Case.project_id == project_id,
            Case.archived_at.is_(None),
            Review.state == ReviewState.APPROVED,
        )
    )
    reviews = db.scalar(
        select(func.count(Review.id)).where(
            Review.project_id == project_id,
            Review.state == ReviewState.PENDING,
        )
    )
    runs = db.scalar(select(func.count(Run.id)).where(Run.project_id == project_id))
    recent = db.scalars(
        select(Run)
        .where(Run.project_id == project_id)
        .order_by(
            Run.created_at.desc(),
            Run.id.desc(),
        )
        .limit(8)
    ).all()
    service = Execution(scope)
    return {
        "role": role,
        "active_cases": active,
        "approved_cases": approved,
        "pending_reviews": reviews,
        "run_total": runs,
        "recent_runs": [run_out(service, run).model_dump(mode="json") for run in recent],
    }
