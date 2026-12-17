"""Postgres access for the multi-report store.

Every query runs in a transaction that first names the phone hash (and patient) it is for; row-level security
then hides everything else, even if a query forgot its filter. The phone comes from WhatsApp, never from text."""
from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.config import settings

log = logging.getLogger("labbot.rag")
_pool: Any = None
_pool_url = ""


def enabled() -> bool:
    return bool(settings.database_url)


def phone_hash(phone: str) -> str:
    if not settings.rag_hash_key:
        raise RuntimeError("RAG_HASH_KEY must be set when DATABASE_URL is set")
    return hmac.new(settings.rag_hash_key.encode(), phone.encode(), hashlib.sha256).hexdigest()


def _get_pool():  # noqa: ANN202 - psycopg is imported only when the store is used
    global _pool, _pool_url
    if _pool is None or _pool_url != settings.database_url:
        close()
        from pgvector.psycopg import register_vector
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        _pool = ConnectionPool(settings.database_url, min_size=1, max_size=8, timeout=3, open=True,
                               kwargs={"row_factory": dict_row}, configure=register_vector)
        _pool_url = settings.database_url
    return _pool


def close() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def session(phone: str, patient_id: int | None = None) -> Iterator[Any]:
    """One transaction that can only see this phone's rows (and, for reports, this patient's)."""
    ph = phone_hash(phone)
    with _get_pool().connection() as conn, conn.transaction():
        conn.execute("SELECT set_config('app.phone_hash', %s, true), set_config('app.patient_id', '', true)", (ph,))
        if patient_id is not None:
            own = conn.execute("SELECT id FROM patients WHERE id = %s AND phone_hash = %s", (patient_id, ph)).fetchone()
            if not own:
                raise PermissionError("patient does not belong to this phone")
            conn.execute("SELECT set_config('app.patient_id', %s, true)", (str(patient_id),))
        yield conn


def _match(people: list[dict], person_key: str) -> int | None:
    """The person with this name. A report without a name belongs to the phone's only person, if there is just one."""
    exact = next((p["id"] for p in people if p["person_key"] == person_key), None)
    return exact or (people[0]["id"] if len(people) == 1 and not (person_key and people[0]["person_key"]) else None)


def patient_id(phone: str, person_key: str) -> int | None:
    with session(phone) as c:
        return _match(c.execute("SELECT id, person_key FROM patients WHERE phone_hash = %s", (phone_hash(phone),)).fetchall(), person_key)


def upsert_patient(phone: str, person_key: str, name: str | None, age: float | None, sex: str | None) -> int:
    with session(phone) as c:
        known = _match(c.execute("SELECT id, person_key FROM patients WHERE phone_hash = %s", (phone_hash(phone),)).fetchall(), person_key)
        if known:
            c.execute("UPDATE patients SET person_key = coalesce(nullif(%s, ''), person_key), name = coalesce(%s, name), "
                      "age = coalesce(%s, age), sex = coalesce(%s, sex) WHERE id = %s", (person_key, name, age, sex, known))
            return known
        return c.execute(
            "INSERT INTO patients (phone_hash, person_key, name, age, sex) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (phone_hash, person_key) DO UPDATE SET name = coalesce(excluded.name, patients.name), "
            "age = coalesce(excluded.age, patients.age), sex = coalesce(excluded.sex, patients.sex) RETURNING id",
            (phone_hash(phone), person_key, name, age, sex)).fetchone()["id"]


def erase_phone(phone: str) -> int:
    """Deletion done by the lab: patients go, and everything under them by cascade."""
    with session(phone) as c:
        return c.execute("DELETE FROM patients WHERE phone_hash = %s", (phone_hash(phone),)).rowcount


def purge(cutoff) -> int:  # noqa: ANN001
    with _get_pool().connection() as conn:
        return conn.execute("SELECT purge_old_reports(%s) AS n", (cutoff,)).fetchone()["n"]


def apply_schema(admin_url: str, app_url: str) -> None:
    """Create the app role and the tables (owner connection; used by scripts/setup_rag.py and the tests)."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict
    app = conninfo_to_dict(app_url)
    role, password = str(app["user"]), str(app["password"])
    if not role.isidentifier():
        raise ValueError("the app role name must be a plain word")
    ddl = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    ddl = ddl.replace("{dim}", str(int(settings.embed_dim))).replace("{role}", role)
    with psycopg.connect(admin_url, autocommit=True) as c:
        exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        c.execute(sql.SQL("{} ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD {}").format(
            sql.SQL("ALTER" if exists else "CREATE"), sql.Identifier(role), sql.Literal(password)))
        with c.transaction():
            c.execute(ddl)
