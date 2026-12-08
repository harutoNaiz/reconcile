"""Tests run on SQLite by default. Set RECONCILE_TEST_PG to a Postgres URL (CI does) to run the same tests there,
each in its own throwaway schema."""
import os
import uuid

import pytest

PG = os.environ.get("RECONCILE_TEST_PG")


@pytest.fixture
def db_url(tmp_path):
    if not PG:
        yield str(tmp_path / "ledger.db")
        return
    import psycopg
    schema = "t_" + uuid.uuid4().hex[:12]
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f"CREATE SCHEMA {schema}")
    yield f"{PG}{'&' if '?' in PG else '?'}options=-csearch_path%3D{schema}"
    with psycopg.connect(PG, autocommit=True) as c:
        c.execute(f"DROP SCHEMA {schema} CASCADE")
