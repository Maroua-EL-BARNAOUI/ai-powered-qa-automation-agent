from contextlib import contextmanager
from hashlib import sha256

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import connect, sql
from psycopg.rows import dict_row
from sqlalchemy.engine import make_url


def checkpoint_schema_name(backend_schema):
    return f"qa_graph_{sha256(backend_schema.encode()).hexdigest()[:24]}"


@contextmanager
def postgres_checkpoints(database_url: str):
    url = make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)
    with connect(url, autocommit=True, row_factory=dict_row, prepare_threshold=0) as connection:
        backend_schema = connection.execute("SELECT current_schema() AS name").fetchone()["name"]
        if backend_schema is None:
            raise RuntimeError("The application database schema is unavailable.")
        identifier = sql.Identifier(checkpoint_schema_name(backend_schema))
        connection.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(identifier))
        connection.execute(sql.SQL("SET search_path TO {}").format(identifier))
        saver = PostgresSaver(connection)
        saver.setup()
        yield saver
