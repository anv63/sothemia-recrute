import hashlib
import hmac
import os
import secrets
import sqlite3
from pathlib import Path

from config import supabase_store

# SOTHEMA_DB_PATH lets tests run against a scratch copy; production uses resume_data.db.
DB_PATH = Path(os.environ.get('SOTHEMA_DB_PATH') or Path(__file__).resolve().parent.parent / 'resume_data.db')

ROLES = {"admin": "Administrateur RH", "recruteur": "Recruteur"}


def _hash_password(password):
    """Return a salted PBKDF2 password hash for storage."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 310000)
    return f"pbkdf2_sha256$310000${salt.hex()}${digest.hex()}"


def _verify_password(password, stored):
    """Verify a modern hash and identify legacy clear-text values."""
    if not stored:
        return False, False
    if stored.startswith('pbkdf2_sha256$'):
        try:
            _, iterations, salt_hex, digest_hex = stored.split('$', 3)
            candidate = hashlib.pbkdf2_hmac(
                'sha256', password.encode('utf-8'), bytes.fromhex(salt_hex), int(iterations)
            ).hex()
            return hmac.compare_digest(candidate, digest_hex), False
        except (ValueError, TypeError):
            return False, False
    return hmac.compare_digest(password, stored), True


def _rpc_bool(result):
    value = getattr(result, "data", False)
    if isinstance(value, list):
        value = value[0] if value else False
    if isinstance(value, dict):
        value = next(iter(value.values()), False)
    return value is True or str(value).lower() == "true"


def _log_event(action, details, actor):
    import ats_store  # lazy: ats_store imports config at module load
    ats_store.log_event(action, details=details, actor=actor)


def get_database_connection():
    """Create a connection to the local SQLite database."""
    if supabase_store.backend_name() == "supabase":
        raise supabase_store.SupabaseConfigurationError(
            "Local SQLite access is disabled in Supabase ATS mode."
        )
    return sqlite3.connect(DB_PATH)


def init_database():
    """Initialize account tables for local development."""
    if supabase_store.backend_name() == "supabase":
        return
    conn = get_database_connection()
    try:
        conn.execute('''
        CREATE TABLE IF NOT EXISTS admin_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_email TEXT NOT NULL,
            action TEXT NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        ''')
        conn.execute('''
        CREATE TABLE IF NOT EXISTS admin (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            password TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            role TEXT NOT NULL DEFAULT 'recruteur'
        )
        ''')
        columns = {row[1] for row in conn.execute("PRAGMA table_info(admin)")}
        if "role" not in columns:
            # Accounts that predate roles keep full access.
            conn.execute("ALTER TABLE admin ADD COLUMN role TEXT NOT NULL DEFAULT 'recruteur'")
            conn.execute("UPDATE admin SET role = 'admin'")
        conn.commit()
    finally:
        conn.close()


def log_admin_action(admin_email, action):
    """Log admin login/logout actions."""
    if supabase_store.backend_name() == "supabase":
        supabase_store.rpc("ats_log_admin_action", {"p_email": admin_email.strip().lower(), "p_action": action})
        return
    conn = get_database_connection()
    try:
        conn.execute('INSERT INTO admin_logs (admin_email, action) VALUES (?, ?)', (admin_email, action))
        conn.commit()
    except Exception as e:
        print(f"Error logging admin action: {str(e)}")
    finally:
        conn.close()


def verify_admin(email, password):
    """Verify an admin and transparently upgrade legacy clear-text passwords."""
    email = email.strip().lower()
    if supabase_store.backend_name() == "supabase":
        rows = supabase_store.rows(supabase_store.table("admin").select("id,password").eq("email", email).limit(1).execute())
        if not rows:
            return False
        valid, legacy = _verify_password(password, rows[0].get("password"))
        if valid and legacy:
            supabase_store.rpc("ats_update_admin_password", {"p_email": email, "p_password": _hash_password(password)})
        return valid
    conn = get_database_connection()
    try:
        result = conn.execute('SELECT id, password FROM admin WHERE lower(email) = ?', (email,)).fetchone()
        if not result:
            return False
        valid, legacy = _verify_password(password, result[1])
        if valid and legacy:
            conn.execute('UPDATE admin SET password = ? WHERE id = ?', (_hash_password(password), result[0]))
            conn.commit()
        return valid
    except Exception as e:
        print(f"Error verifying admin: {str(e)}")
        conn.rollback()
        return False
    finally:
        conn.close()


def create_first_admin(email, password):
    """Atomically create the initial administrator only when no account exists."""
    email = email.strip().lower()
    if supabase_store.backend_name() == "supabase":
        return _rpc_bool(supabase_store.rpc(
            "ats_create_first_admin", {"p_email": email, "p_password": _hash_password(password)}))
    conn = get_database_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT COUNT(*) FROM admin").fetchone()[0] != 0:
            conn.rollback()
            return False
        conn.execute("INSERT INTO admin (email, password, role) VALUES (?, ?, 'admin')",
                     (email, _hash_password(password)))
        conn.commit()
        return True
    except sqlite3.Error as e:
        print(f"Error creating first admin: {str(e)}")
        conn.rollback()
        return False
    finally:
        conn.close()


def add_admin(email, password, role="recruteur"):
    """Add an account with the given role; returns False for unknown roles or duplicates."""
    if role not in ROLES:
        return False
    email = email.strip().lower()
    password_hash = _hash_password(password)
    if supabase_store.backend_name() == "supabase":
        return _rpc_bool(supabase_store.rpc(
            "ats_add_admin_with_role", {"p_email": email, "p_password": password_hash, "p_role": role}))
    conn = get_database_connection()
    try:
        conn.execute('INSERT INTO admin (email, password, role) VALUES (?, ?, ?)', (email, password_hash, role))
        conn.commit()
        return True
    except Exception as e:
        print(f"Error adding admin: {str(e)}")
        conn.rollback()
        return False
    finally:
        conn.close()


def admin_count():
    """Number of accounts allowed to sign in."""
    if supabase_store.backend_name() == "supabase":
        response = supabase_store.table("admin").select("id", count="exact").limit(1).execute()
        total = getattr(response, "count", None)
        if total is None:
            raise RuntimeError("Supabase did not return an exact admin row count.")
        return int(total)
    conn = get_database_connection()
    try:
        return conn.execute('SELECT COUNT(*) FROM admin').fetchone()[0]
    finally:
        conn.close()


MIGRATION_004_MESSAGE = ("La migration Supabase 004_roles_conversations.sql n'est pas appliquée : la gestion des rôles "
                         "est désactivée et tous les comptes gardent les droits d'administrateur RH.")


def roles_available():
    """False on a Supabase project where migration 004 (account roles) has not been applied."""
    if supabase_store.backend_name() != "supabase":
        return True
    try:
        supabase_store.table("admin").select("role").limit(1).execute()
        return True
    except Exception as exc:
        if supabase_store.is_missing_schema(exc):
            return False
        raise


def list_admins():
    """Accounts as {email, created_at, role} dicts (never password hashes)."""
    if supabase_store.backend_name() == "supabase":
        try:
            rows = supabase_store.rows(
                supabase_store.table("admin").select("email,created_at,role").order("created_at").execute())
        except Exception as exc:
            if not supabase_store.is_missing_schema(exc):
                raise
            # Before migration 004 every account had full rights.
            rows = [dict(r, role="admin") for r in supabase_store.rows(
                supabase_store.table("admin").select("email,created_at").order("created_at").execute())]
        return [{"email": r["email"], "created_at": r["created_at"], "role": r.get("role") or "recruteur"} for r in rows]
    conn = get_database_connection()
    try:
        rows = conn.execute('SELECT email, created_at, role FROM admin ORDER BY created_at, id').fetchall()
        return [{"email": r[0], "created_at": r[1], "role": r[2]} for r in rows]
    finally:
        conn.close()


def admin_role(email):
    """Role of an account, or None when it does not exist."""
    email = (email or "").strip().lower()
    if not email:
        return None
    if supabase_store.backend_name() == "supabase":
        try:
            rows = supabase_store.rows(supabase_store.table("admin").select("role").eq("email", email).limit(1).execute())
            return (rows[0].get("role") or "recruteur") if rows else None
        except Exception as exc:
            if not supabase_store.is_missing_schema(exc):
                raise
            rows = supabase_store.rows(supabase_store.table("admin").select("id").eq("email", email).limit(1).execute())
            return "admin" if rows else None
    conn = get_database_connection()
    try:
        row = conn.execute('SELECT role FROM admin WHERE lower(email) = ?', (email,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def set_admin_role(email, role, actor):
    """Change an account's role; refuses to remove the last administrator."""
    if role not in ROLES:
        return False
    email = (email or "").strip().lower()
    if supabase_store.backend_name() == "supabase":
        return _rpc_bool(supabase_store.rpc(
            "ats_set_admin_role", {"p_email": email, "p_role": role, "p_actor": (actor or "").strip().lower()}))
    conn = get_database_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT role FROM admin WHERE lower(email) = ?", (email,)).fetchone()
        if not row:
            conn.rollback()
            return False
        previous = row[0]
        if previous == "admin" and role != "admin" and \
                conn.execute("SELECT COUNT(*) FROM admin WHERE role = 'admin'").fetchone()[0] <= 1:
            conn.rollback()
            return False
        conn.execute("UPDATE admin SET role = ? WHERE lower(email) = ?", (role, email))
        conn.commit()
    finally:
        conn.close()
    _log_event("admin_role_changed", {"email": email, "from": previous, "to": role}, actor)
    return True


def delete_admin(email, actor):
    """Delete an account; refuses to remove the last administrator."""
    email = (email or "").strip().lower()
    if supabase_store.backend_name() == "supabase":
        return _rpc_bool(supabase_store.rpc(
            "ats_delete_admin", {"p_email": email, "p_actor": (actor or "").strip().lower()}))
    conn = get_database_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT role FROM admin WHERE lower(email) = ?", (email,)).fetchone()
        if not row:
            conn.rollback()
            return False
        if row[0] == "admin" and conn.execute("SELECT COUNT(*) FROM admin WHERE role = 'admin'").fetchone()[0] <= 1:
            conn.rollback()
            return False
        conn.execute("DELETE FROM admin WHERE lower(email) = ?", (email,))
        conn.commit()
        role = row[0]
    finally:
        conn.close()
    _log_event("admin_deleted", {"email": email, "role": role}, actor)
    return True


def update_admin_password(email, current_password, new_password):
    """Change a password after re-checking the current one."""
    if not verify_admin(email, current_password):
        return False
    email = email.strip().lower()
    if supabase_store.backend_name() == "supabase":
        supabase_store.rpc("ats_update_admin_password", {"p_email": email, "p_password": _hash_password(new_password)})
        return True
    conn = get_database_connection()
    try:
        conn.execute('UPDATE admin SET password = ? WHERE lower(email) = ?', (_hash_password(new_password), email))
        conn.commit()
        return True
    finally:
        conn.close()
