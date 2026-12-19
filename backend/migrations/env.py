import os

from alembic import context
from sqlalchemy import create_engine

from qa_agent.persistence import (
    browser_models,  # noqa: F401
    execution_models,  # noqa: F401
    jira_models,  # noqa: F401
    knowledge_models,  # noqa: F401
    requirement_models,  # noqa: F401
)
from qa_agent.persistence.models import Base

database_url = os.environ.get("QA_DATABASE_URL")
if not database_url:
    raise RuntimeError("Set QA_DATABASE_URL before running migrations.")

if context.is_offline_mode():
    context.configure(url=database_url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url, hide_parameters=True)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
