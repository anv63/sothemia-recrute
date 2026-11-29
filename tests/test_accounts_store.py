import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import ats_store
from config import database, supabase_store


@pytest.fixture
def sqlite_db(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.delenv("SOTHEMA_SUPABASE_URL", raising=False)
    monkeypatch.delenv("SOTHEMA_SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setattr(ats_store, "DB_PATH", path)
    monkeypatch.setattr(database, "DB_PATH", path)
    ats_store.init_ats_db()
    database.init_database()
    return path


def _audit_at(path, action, actor, when):
    with sqlite3.connect(path) as connection:
        connection.execute("INSERT INTO ats_audit_log(action,details,created_at,actor) VALUES (?,?,?,?)",
                           (action, None, when.isoformat(timespec="seconds"), actor))


# --- roles and accounts ---

def test_first_admin_is_admin_and_added_accounts_default_to_recruiter(sqlite_db):
    assert database.create_first_admin("Boss@Example.com", "long-password") is True
    assert database.create_first_admin("other@example.com", "long-password") is False
    assert database.add_admin("rec@example.com", "long-password") is True
    assert database.add_admin("rec@example.com", "long-password") is False
    assert database.add_admin("bad@example.com", "long-password", role="root") is False
    assert database.admin_role("boss@example.com") == "admin"
    assert database.admin_role("REC@example.com") == "recruteur"
    assert database.admin_role("nobody@example.com") is None
    accounts = {a["email"]: a for a in database.list_admins()}
    assert accounts["boss@example.com"]["role"] == "admin"
    assert set(accounts["rec@example.com"]) == {"email", "created_at", "role"}
    assert database.verify_admin("boss@example.com", "long-password")


def test_existing_accounts_become_admin_when_role_column_is_added(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    monkeypatch.delenv("SOTHEMA_SUPABASE_URL", raising=False)
    monkeypatch.delenv("SOTHEMA_SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setattr(database, "DB_PATH", path)
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE admin (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE, "
                           "password TEXT NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        connection.execute("INSERT INTO admin(email,password) VALUES ('old@example.com','x')")
    database.init_database()
    database.init_database()
    assert database.admin_role("old@example.com") == "admin"


def test_last_admin_cannot_be_demoted_or_deleted(sqlite_db):
    database.create_first_admin("boss@example.com", "long-password")
    database.add_admin("rec@example.com", "long-password")
    assert database.set_admin_role("boss@example.com", "recruteur", "boss@example.com") is False
    assert database.delete_admin("boss@example.com", "boss@example.com") is False
    assert database.set_admin_role("rec@example.com", "superuser", "boss@example.com") is False
    assert database.set_admin_role("ghost@example.com", "admin", "boss@example.com") is False
    assert database.admin_role("boss@example.com") == "admin"


def test_role_change_and_delete_are_audited(sqlite_db):
    database.create_first_admin("boss@example.com", "long-password")
    database.add_admin("rec@example.com", "long-password")
    assert database.set_admin_role("rec@example.com", "admin", "boss@example.com") is True
    assert database.set_admin_role("boss@example.com", "recruteur", "rec@example.com") is True
    assert database.delete_admin("rec@example.com", "boss@example.com") is False
    assert database.set_admin_role("boss@example.com", "admin", "boss@example.com") is True
    assert database.delete_admin("rec@example.com", "boss@example.com") is True
    actions = [(e["action"], e["actor"]) for e in ats_store.list_audit()]
    assert ("admin_role_changed", "boss@example.com") in actions
    assert ("admin_deleted", "boss@example.com") in actions
    assert database.admin_role("rec@example.com") is None


def test_supabase_role_operations_use_atomic_rpcs(monkeypatch):
    calls = []
    monkeypatch.setattr(supabase_store, "backend_name", lambda: "supabase")
    monkeypatch.setattr(supabase_store, "rpc",
                        lambda name, params: calls.append((name, params)) or SimpleNamespace(data=True))
    assert database.add_admin("Rec@Example.com", "long-password", "recruteur") is True
    assert database.set_admin_role("rec@example.com", "admin", "Boss@Example.com") is True
    assert database.delete_admin("rec@example.com", "boss@example.com") is True
    assert database.add_admin("x@example.com", "long-password", "root") is False
    names = [name for name, _ in calls]
    assert names == ["ats_add_admin_with_role", "ats_set_admin_role", "ats_delete_admin"]
    assert calls[0][1]["p_email"] == "rec@example.com" and calls[0][1]["p_role"] == "recruteur"
    assert calls[1][1] == {"p_email": "rec@example.com", "p_role": "admin", "p_actor": "boss@example.com"}


def test_supabase_list_admins_returns_role_dicts(monkeypatch):
    rows = [{"email": "a@example.com", "created_at": "2026-01-01", "role": "admin"},
            {"email": "b@example.com", "created_at": "2026-01-02", "role": None}]

    class Query:
        def select(self, *_a, **_k): return self
        def order(self, *_a, **_k): return self
        def execute(self): return SimpleNamespace(data=rows)

    monkeypatch.setattr(supabase_store, "backend_name", lambda: "supabase")
    monkeypatch.setattr(supabase_store, "table", lambda _n: Query())
    assert database.list_admins() == [
        {"email": "a@example.com", "created_at": "2026-01-01", "role": "admin"},
        {"email": "b@example.com", "created_at": "2026-01-02", "role": "recruteur"}]


# --- login throttling ---

def test_login_lock_after_repeated_failures(sqlite_db):
    assert ats_store.login_lock_seconds("rh@example.com") == 0
    for _ in range(4):
        ats_store.log_event("login_failed", details={"email": "rh@example.com"}, actor="rh@example.com")
    assert ats_store.login_lock_seconds("rh@example.com") == 0
    ats_store.log_event("login_failed", details={"email": "rh@example.com"}, actor="rh@example.com")
    remaining = ats_store.login_lock_seconds("  RH@example.com ")
    assert 14 * 60 < remaining <= 15 * 60 + 1
    assert ats_store.login_lock_seconds("other@example.com") == 0


def test_login_lock_ignores_old_failures_and_expires(sqlite_db):
    now = datetime.now(timezone.utc)
    for minutes in (30, 29, 28, 27, 26):
        _audit_at(sqlite_db, "login_failed", "rh@example.com", now - timedelta(minutes=minutes))
    assert ats_store.login_lock_seconds("rh@example.com") == 0
    for minutes in (14, 10, 8, 6, 2):
        _audit_at(sqlite_db, "login_failed", "rh@example.com", now - timedelta(minutes=minutes))
    remaining = ats_store.login_lock_seconds("rh@example.com")
    assert 0 < remaining <= 61  # the oldest failure leaves the window in about a minute
    assert ats_store.login_lock_seconds("rh@example.com", max_failures=6) == 0


def test_supabase_login_lock_queries_audit_log(monkeypatch):
    now = datetime.now(timezone.utc)
    stamps = [(now - timedelta(minutes=m)).isoformat() for m in (9, 7, 5, 3, 1)]
    seen = []

    class Query:
        def select(self, *_a, **_k): return self
        def eq(self, key, value): seen.append((key, value)); return self
        def gte(self, key, _value): seen.append((key, "since")); return self
        def order(self, *_a, **_k): return self
        def execute(self): return SimpleNamespace(data=[{"created_at": s} for s in stamps])

    monkeypatch.setattr(ats_store, "backend_name", lambda: "supabase")
    monkeypatch.setattr(supabase_store, "table", lambda _n: Query())
    remaining = ats_store.login_lock_seconds("RH@example.com")
    assert 5 * 60 < remaining <= 6 * 60 + 1
    assert ("action", "login_failed") in seen and ("actor", "rh@example.com") in seen


# --- conversations ---

def test_conversation_lifecycle_is_scoped_to_owner(sqlite_db):
    first = ats_store.save_conversation("a@example.com", "  Hello  ", [{"role": "user", "content": "hi"}])
    second = ats_store.save_conversation("a@example.com", "x" * 300, [])
    ats_store.save_conversation("b@example.com", "Private", [])
    listed = ats_store.list_conversations("a@example.com")
    assert [c["id"] for c in listed] == [second, first]
    assert len(listed[0]["title"]) == 120 and set(listed[0]) == {"id", "title", "updated_at"}
    assert ats_store.get_conversation(first, "a@example.com")["messages"] == [{"role": "user", "content": "hi"}]
    assert ats_store.get_conversation(first, "a@example.com")["title"] == "Hello"
    assert ats_store.get_conversation(first, "b@example.com") is None

    assert ats_store.save_conversation("a@example.com", "Renamed", [{"role": "user", "content": "2"}], first) == first
    assert ats_store.get_conversation(first, "a@example.com")["title"] == "Renamed"
    # Another owner's id is never overwritten.
    hijack = ats_store.save_conversation("b@example.com", "Mine", [], first)
    assert hijack != first
    assert ats_store.get_conversation(first, "a@example.com")["title"] == "Renamed"

    assert ats_store.delete_conversation(first, "b@example.com") is False
    assert ats_store.delete_conversation(first, "a@example.com") is True
    assert ats_store.get_conversation(first, "a@example.com") is None
    assert len(ats_store.list_conversations("a@example.com", limit=1)) == 1


def test_conversation_messages_are_capped_by_dropping_oldest(sqlite_db):
    messages = [{"role": "user", "content": f"{i}-" + "x" * 100_000} for i in range(10)]
    cid = ats_store.save_conversation("a@example.com", "Big", messages)
    stored = ats_store.get_conversation(cid, "a@example.com")["messages"]
    assert 0 < len(stored) < 10
    assert stored[-1] == messages[-1]
    assert len(json.dumps(stored, ensure_ascii=False).encode()) <= ats_store.MAX_CONVERSATION_BYTES


# --- PostgREST filter hardening ---

def test_supabase_search_term_cannot_alter_or_filter(monkeypatch):
    captured = []

    class Query:
        def select(self, *_a, **_k): return self
        def or_(self, expression): captured.append(expression); return self
        def order(self, *_a, **_k): return self
        def execute(self): return SimpleNamespace(data=[])

    monkeypatch.setattr(ats_store, "backend_name", lambda: "supabase")
    monkeypatch.setattr(supabase_store, "table", lambda _n: Query())
    hostile = 'x%),email.neq.a, id.gt.0 ("*":\\\n\t y'
    ats_store.list_candidates(hostile)
    expression = captured[0]
    assert expression == ("full_name.ilike.%x email neq a id gt 0 y%,email.ilike.%x email neq a id gt 0 y%,"
                          "raw_text.ilike.%x email neq a id gt 0 y%,source_filename.ilike.%x email neq a id gt 0 y%")
    assert expression.count(",") == 3
    ats_store.list_candidates('.,()*:"%')
    assert len(captured) == 1  # nothing left to filter on
