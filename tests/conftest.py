import psycopg
import pytest
from alembic import command
from alembic.config import Config

from ingest.cli import ALEMBIC_INI
from ingest.config import load_settings
from tests.support import truncate_raw


@pytest.fixture(scope="session")
def settings():
    return load_settings()


@pytest.fixture(scope="session")
def test_db(settings):
    with psycopg.connect(settings.dsn("postgres"), autocommit=True) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (settings.pg_test_db,)
        ).fetchone()
        if not exists:
            admin.execute(f'CREATE DATABASE "{settings.pg_test_db}"')
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(settings.pg_test_db))
    command.upgrade(cfg, "head")
    return settings.pg_test_db


@pytest.fixture
def conn(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        yield c
