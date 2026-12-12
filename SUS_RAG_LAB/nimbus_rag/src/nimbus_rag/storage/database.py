
"""
NimbusDesk - PostgreSQL Database Infrastructure
================================================

Responsibilities:
1. Create the SQLAlchemy database engine.
2. Configure connection pooling.
3. Provide reusable database sessions.
4. Provide a FastAPI-compatible database dependency.
5. Verify connectivity to PostgreSQL.

Architecture:
PostgreSQL is the canonical relational store.
Qdrant stores vectors and searchable payloads.

All database credentials are obtained through Pydantic Settings.
This module never hardcodes passwords or connection strings.
"""

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from nimbus_rag.config.settings import get_settings


# ---------------------------------------------------------------------
# DATABASE ENGINE
# ---------------------------------------------------------------------

settings = get_settings()

# pool_pre_ping checks connections before reuse, preventing failures
# caused by stale connections after PostgreSQL restarts.
#
# A modest pool is sufficient for our local development workload.
# We can tune it later using measured concurrent request load.

engine = create_engine(
    settings.postgres_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
    pool_timeout=30,
    pool_recycle=1800,
    connect_args={
        "application_name": "nimbusdesk-rag",
    },
)


# ---------------------------------------------------------------------
# SESSION FACTORY
# ---------------------------------------------------------------------

# A session represents a unit of database interaction.
# Sessions are created when needed, not shared between requests.
#
# expire_on_commit=False allows already-loaded objects to remain
# accessible after a transaction commits.

SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


# ---------------------------------------------------------------------
# DATABASE DEPENDENCY
# ---------------------------------------------------------------------

def get_db() -> Generator[Session, None, None]:
    """
    Provide a database session and guarantee its cleanup.

    Intended for FastAPI dependency injection.

    Yields:
        Session: An active SQLAlchemy database session.

    Design decision:
        Each API request receives its own session.
        The session is always closed, including when an exception occurs.

        Transaction commits and rollbacks are controlled by the
        service layer rather than automatically performed here.
    """

    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------------
# DATABASE CONNECTIVITY CHECK
# ---------------------------------------------------------------------

def check_database_connection() -> dict[str, str]:
    """
    Verify PostgreSQL connectivity and identify the connected database.

    Returns:
        dict: Database name, connected user and PostgreSQL version.

    Raises:
        SQLAlchemyError: When PostgreSQL cannot be reached or queried.

    This function performs a read-only query and does not create,
    modify or delete any database objects.
    """

    try:
        with engine.connect() as connection:
            result = connection.execute(
                text(
                    """
                    SELECT
                        current_database(),
                        current_user,
                        version()
                    """
                )
            ).one()

            return {
                "database": result[0],
                "user": result[1],
                "version": result[2],
            }

    except SQLAlchemyError:
        # Preserve the original database exception for diagnostics.
        raise


# ---------------------------------------------------------------------
# ENGINE SHUTDOWN
# ---------------------------------------------------------------------

def close_database_connections() -> None:
    """
    Dispose of pooled connections during application shutdown.

    SQLAlchemy closes idle pooled connections and allows the engine
    to establish fresh connections when needed again.
    """

    engine.dispose()
    