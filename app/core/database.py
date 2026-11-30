from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings

url = make_url(settings.database_url)

connect_args: dict = {}
if url.get_backend_name() == "sqlite":
    # SQLite needs this flag with FastAPI's threaded request handling.
    connect_args = {"check_same_thread": False}
elif url.host and url.host.endswith("tidbcloud.com"):
    # TiDB Cloud public endpoints require TLS.
    import certifi

    connect_args = {"ssl": {"ca": certifi.where()}}

engine = create_engine(
    url,
    connect_args=connect_args,
    pool_pre_ping=True,
    # TiDB Cloud drops idle connections after a few minutes; recycle before that.
    pool_recycle=240,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    """All SQLAlchemy models inherit from this."""


def ensure_database() -> None:
    """On MySQL/TiDB, create the target database if it does not exist yet."""
    if url.get_backend_name() != "mysql" or not url.database:
        return
        server_url = URL.create(
        drivername=url.drivername,
        username=url.username,
        password=url.password,
        host=url.host,
        port=url.port,
        query=url.query,
    )
    server_engine = create_engine(server_url, connect_args=connect_args)
    with server_engine.begin() as conn:
        conn.execute(text(f"CREATE DATABASE IF NOT EXISTS `{url.database}`"))
    server_engine.dispose()


def get_db():
    """FastAPI dependency: one DB session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
