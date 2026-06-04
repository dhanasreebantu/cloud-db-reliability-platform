"""
utils/db_connection.py
Database connection manager using SQLAlchemy with connection pooling.
Supports both PostgreSQL and MySQL RDS instances.
"""

import os
import json
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool
from src.utils.aws_clients import get_secrets_client, get_logger

logger = get_logger(__name__)


def _fetch_secret(secret_name: str) -> dict:
    """Fetch DB credentials from AWS Secrets Manager."""
    client = get_secrets_client()
    response = client.get_secret_value(SecretId=secret_name)
    return json.loads(response["SecretString"])


def get_db_url(engine_type: str = "postgresql") -> str:
    """
    Build the DB connection URL.
    Reads from env vars first, falls back to Secrets Manager.
    """
    secret_name = os.getenv("DB_SECRET_NAME")
    if secret_name:
        creds = _fetch_secret(secret_name)
        host = creds["host"]
        port = creds["port"]
        dbname = creds["dbname"]
        user = creds["username"]
        password = creds["password"]
    else:
        host = os.environ["DB_HOST"]
        port = os.getenv("DB_PORT", "5432")
        dbname = os.environ["DB_NAME"]
        user = os.environ["DB_USER"]
        password = os.environ["DB_PASSWORD"]

    if engine_type == "mysql":
        return f"mysql+pymysql://{user}:{password}@{host}:{port}/{dbname}"
    return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{dbname}"


class DatabaseManager:
    """Thread-safe database manager with connection pooling."""

    def __init__(self, engine_type: str = "postgresql"):
        self.engine_type = engine_type
        self.engine = create_engine(
            get_db_url(engine_type),
            poolclass=QueuePool,
            pool_size=5,
            max_overflow=10,
            pool_pre_ping=True,
            pool_recycle=3600,
        )
        self.Session = sessionmaker(bind=self.engine)
        logger.info(f"DatabaseManager initialized for {engine_type}")

    def execute_query(self, query: str, params: dict = None) -> list[dict]:
        """Execute a raw SQL query and return rows as list of dicts."""
        with self.engine.connect() as conn:
            result = conn.execute(text(query), params or {})
            columns = result.keys()
            return [dict(zip(columns, row)) for row in result.fetchall()]

    def test_connection(self) -> bool:
        """Ping the database to verify connectivity."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.info("Database connection test passed ✓")
            return True
        except Exception as e:
            logger.error(f"Database connection test failed: {e}")
            return False

    def get_session(self):
        return self.Session()
