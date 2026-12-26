import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from accessreplay.db import Database, initial, migrate, now
from accessreplay.demo import EXAMPLE
from accessreplay.models import Definition, State


@pytest.fixture
def directory():
    return Definition.model_validate_json(EXAMPLE.read_bytes())


@pytest.fixture
def state(directory):
    return State(directory=directory)


@pytest.fixture
def dsn():
    url = os.getenv("ACCESSREPLAY_TEST_DATABASE")
    if not url:
        pytest.skip("set ACCESSREPLAY_TEST_DATABASE to a disposable PostgreSQL database")
    schema = "test_" + uuid4().hex
    identifier = sql.Identifier(schema)
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(identifier))
        try:
            connection = make_conninfo(url, options=f"-c search_path={schema}")
            migrate(connection)
            yield connection
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(identifier))


@pytest.fixture
def store(dsn, directory):
    database = Database(dsn)
    with database.pool:
        with database.connect() as db:
            for tenant in ("north", "south"):
                initial(db, tenant, directory, now(db))
        yield database
