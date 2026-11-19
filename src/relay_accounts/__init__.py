"""Local accounts, revocable sessions, and participant-only conversations."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
from pathlib import Path
import re
import secrets
import sqlite3
import time
import uuid

SESSION_SECONDS = 7 * 24 * 60 * 60
PASSWORD_ITERATIONS = 600_000
MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024


class AccountError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def public_user(row):
    return {name: row[name] for name in ("id", "username", "display_name", "role")}


def validate_role(value):
    if value not in ("sender", "receiver"):
        raise AccountError("Choose Sender or Receiver.")
    return value


def normalize_username(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_]{3,24}", value):
        raise AccountError("Use 3–24 letters, numbers, or underscores for your username.")
    return value.lower()


class AccountStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL, role TEXT NOT NULL,
                    salt TEXT NOT NULL, password_hash TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                    csrf TEXT NOT NULL, expires REAL NOT NULL, role TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS attempts (scope TEXT NOT NULL, at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS attempts_scope ON attempts(scope, at);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender_id TEXT NOT NULL REFERENCES users(id),
                    recipient_id TEXT NOT NULL REFERENCES users(id), body TEXT NOT NULL,
                    file_name TEXT, mime TEXT, file_data BLOB, created REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS messages_recipient ON messages(recipient_id, id);
                CREATE INDEX IF NOT EXISTS messages_sender ON messages(sender_id, id);
            """)
            # Preserve accounts and existing sessions when upgrading the local database.
            if "role" not in {row["name"] for row in db.execute("PRAGMA table_info(sessions)")}:
                db.execute("ALTER TABLE sessions ADD COLUMN role TEXT")
                db.execute("UPDATE sessions SET role=(SELECT role FROM users WHERE users.id=sessions.user_id)")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _throttle(self, scopes):
        now = time.time()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM attempts WHERE at < ?", (now - 600,))
            for scope, limit in scopes:
                count = db.execute("SELECT COUNT(*) FROM attempts WHERE scope=? AND at>=?", (scope, now - 600)).fetchone()[0]
                if count >= limit:
                    raise AccountError("Too many attempts. Please try again in 10 minutes.", 429)
            db.executemany("INSERT INTO attempts(scope, at) VALUES (?,?)", [(scope, now) for scope, _ in scopes])

    def register(self, username, password, display_name, role="sender", client="local"):
        username = normalize_username(username)
        validate_role(role)
        if not isinstance(password, str) or not 10 <= len(password) <= 128:
            raise AccountError("Choose a password with 10–128 characters.")
        if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 60:
            raise AccountError("Enter a display name with 1–60 characters.")
        self._throttle([("register:" + client, 10)])
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PASSWORD_ITERATIONS).hex()
        user_id = uuid.uuid4().hex
        try:
            with self.connection() as db:
                db.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?)", (user_id, username, display_name.strip(), role, salt, digest, time.time()))
        except sqlite3.IntegrityError as error:
            raise AccountError("That username is taken. Choose another.", 409) from error
        return self._new_session(user_id, role)

    def login(self, username, password, role=None, client="local"):
        try:
            username = normalize_username(username)
        except AccountError:
            username = ""
        if role is not None:
            validate_role(role)
        self._throttle([("login-ip:" + client, 30), ("login-user:" + username, 8)])
        with self.connection() as db:
            row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        valid_input = isinstance(password, str) and len(password) <= 128
        candidate = password if valid_input else "invalid"
        salt = bytes.fromhex(row["salt"]) if row else bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", candidate.encode("utf-8"), salt, PASSWORD_ITERATIONS).hex()
        if not row or not valid_input or not hmac.compare_digest(digest, row["password_hash"]):
            raise AccountError("Username or password is incorrect.", 401)
        with self.connection() as db:
            db.execute("DELETE FROM attempts WHERE scope=?", ("login-user:" + username,))
            if role is not None:
                db.execute("UPDATE users SET role=? WHERE id=?", (role, row["id"]))
        return self._new_session(row["id"], role or row["role"])

    def _new_session(self, user_id, role):
        validate_role(role)
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (time.time(),))
            db.execute("INSERT INTO sessions(token_hash,user_id,csrf,expires,role) VALUES (?,?,?,?,?)", (hashlib.sha256(token.encode()).hexdigest(), user_id, csrf, time.time() + SESSION_SECONDS, role))
        return token, self.session(token)

    def session(self, token):
        if not isinstance(token, str) or len(token) != 43:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.connection() as db:
            row = db.execute("SELECT u.*, s.csrf,s.role AS session_role FROM sessions s JOIN users u ON u.id=s.user_id WHERE token_hash=? AND expires>?", (digest, time.time())).fetchone()
        if not row:
            return None
        user = public_user(row)
        user["role"] = row["session_role"]
        return {"user": user, "csrf": row["csrf"]}

    def logout(self, token):
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    def change_role(self, user_id, role):
        validate_role(role)
        with self.connection() as db:
            db.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
            return public_user(db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def people(self, user_id, query, role=None):
        if not isinstance(query, str) or not re.fullmatch(r"[a-zA-Z0-9_]{2,24}", query):
            raise AccountError("Search by at least two username characters.")
        escaped = query.lower().replace("_", "!_") + "%"
        if role is not None:
            validate_role(role)
        role_filter = " AND role=?" if role else ""
        params = (user_id, escaped, role) if role else (user_id, escaped)
        with self.connection() as db:
            rows = db.execute("SELECT id,username,display_name,role FROM users WHERE id!=? AND username LIKE ? ESCAPE '!'" + role_filter + " ORDER BY username LIMIT 20", params).fetchall()
        return [public_user(row) for row in rows]

    def conversations(self, user_id):
        with self.connection() as db:
            rows = db.execute("""
                SELECT u.id,u.username,u.display_name,u.role,m.id AS message_id,m.body,m.file_name,m.created
                FROM messages m JOIN (
                    SELECT CASE WHEN sender_id=? THEN recipient_id ELSE sender_id END AS peer, MAX(id) AS last_id
                    FROM messages WHERE sender_id=? OR recipient_id=? GROUP BY peer
                ) latest ON m.id=latest.last_id JOIN users u ON u.id=latest.peer
                ORDER BY m.id DESC LIMIT 50
            """, (user_id, user_id, user_id)).fetchall()
        return [{"user": public_user(row), "last_message_id": row["message_id"],
                 "preview": row["body"][:90] or row["file_name"], "created_at": timestamp(row["created"])} for row in rows]

    def thread(self, user_id, peer_id, after=None, before=None):
        if not isinstance(peer_id, str) or peer_id == user_id:
            raise AccountError("Choose another user.")
        if any(value is not None and (not isinstance(value, int) or value < 0) for value in (after, before)) or (after is not None and before is not None):
            raise AccountError("Invalid message cursor.")
        with self.connection() as db:
            peer = db.execute("SELECT * FROM users WHERE id=?", (peer_id,)).fetchone()
            if not peer:
                raise AccountError("User not found.", 404)
            condition = "((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?))"
            params = [user_id, peer_id, peer_id, user_id]
            if after is not None:
                condition += " AND id>?"
                params.append(after)
            elif before is not None:
                condition += " AND id<?"
                params.append(before)
            order = "ASC" if after is not None else "DESC"
            rows = db.execute(f"SELECT id,sender_id,recipient_id,body,file_name,mime,LENGTH(file_data) AS file_size,created FROM messages WHERE {condition} ORDER BY id {order} LIMIT 101", params).fetchall()
            more = len(rows) > 100
            rows = rows[:100]
            if after is None:
                rows = list(reversed(rows))
        return {"peer": public_user(peer), "messages": [self._message(row) for row in rows], "has_more": more}

    @staticmethod
    def _message(row):
        attachment = None
        if row["file_name"]:
            attachment = {"name": row["file_name"], "mime": row["mime"], "size": row["file_size"],
                          "url": f"/api/chat/files/{row['id']}"}
        return {"id": row["id"], "sender_id": row["sender_id"], "recipient_id": row["recipient_id"],
                "text": row["body"], "attachment": attachment, "created_at": timestamp(row["created"])}

    def send(self, user_id, peer_id, text, attachment=None):
        if not isinstance(peer_id, str) or peer_id == user_id:
            raise AccountError("Choose another user.")
        if not isinstance(text, str) or len(text) > 4000 or (not text.strip() and not attachment):
            raise AccountError("Write a message (up to 4,000 characters) or attach a file.")
        if attachment:
            name, mime, raw = attachment
            if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_ATTACHMENT_BYTES:
                raise AccountError("Choose a file up to 12 MiB.")
            if not isinstance(name, str) or not 1 <= len(name) <= 120 or any(ord(c) < 32 for c in name) or any(c in name for c in '/\\'):
                raise AccountError("Use a simple file name, up to 120 characters.")
            if mime not in {"image/png", "image/jpeg", "image/webp", "text/plain"}:
                raise AccountError("Choose a PNG, JPEG, WebP, or UTF-8 TXT file.")
        else:
            name = mime = raw = None
        self._throttle([("messages:" + user_id, 120)])
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM users WHERE id=?", (peer_id,)).fetchone():
                raise AccountError("User not found.", 404)
            cursor = db.execute("INSERT INTO messages(sender_id,recipient_id,body,file_name,mime,file_data,created) VALUES (?,?,?,?,?,?,?)", (user_id, peer_id, text, name, mime, raw, time.time()))
            row = db.execute("SELECT id,sender_id,recipient_id,body,file_name,mime,LENGTH(file_data) AS file_size,created FROM messages WHERE id=?", (cursor.lastrowid,)).fetchone()
        return self._message(row)

    def attachment(self, user_id, message_id):
        with self.connection() as db:
            row = db.execute("SELECT file_name,mime,file_data FROM messages WHERE id=? AND (sender_id=? OR recipient_id=?) AND file_data IS NOT NULL", (message_id, user_id, user_id)).fetchone()
        if not row:
            raise AccountError("File not found.", 404)
        return row["file_name"], row["mime"], row["file_data"]
