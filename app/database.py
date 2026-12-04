from collections.abc import Iterator
from pathlib import Path
from sqlite3 import Connection

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.config import PROJECT_ROOT


class Base(DeclarativeBase):
    pass


def create_database(database_url: str) -> tuple[Engine, sessionmaker[Session]]:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise ValueError("DATABASE_URL должна использовать SQLite")

    if not url.database or url.database == ":memory:":
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    else:
        database_path = Path(url.database)
        if not database_path.is_absolute():
            url = url.set(database=str(PROJECT_ROOT / database_path))
        engine = create_engine(url)

    event.listen(engine, "connect", enable_foreign_keys)
    return engine, sessionmaker(bind=engine)


def enable_foreign_keys(connection: Connection, _record: object) -> None:
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
    finally:
        cursor.close()


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session
