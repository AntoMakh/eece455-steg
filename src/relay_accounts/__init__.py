"""Local accounts, revocable sessions, and participant-only conversations."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
import uuid

SESSION_SECONDS = 7 * 24 * 60 * 60
ONLINE_SECONDS = 30          # seen within this window counts as online
TYPING_SECONDS = 5           # a typing signal lasts this long unless renewed
TOUCH_INTERVAL = 10          # minimum seconds between presence writes per user
PASSWORD_ITERATIONS = 600_000
MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024


class AccountError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def public_user(row):
    return {name: row[name] for name in ("id", "username", "display_name")}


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
                    display_name TEXT NOT NULL,
                    salt TEXT NOT NULL, password_hash TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
                    csrf TEXT NOT NULL, expires REAL NOT NULL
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
                CREATE TABLE IF NOT EXISTS presence (
                    user_id TEXT PRIMARY KEY REFERENCES users(id), last_seen REAL NOT NULL,
                    typing_to TEXT, typing_until REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS progress (
                    user_id TEXT PRIMARY KEY REFERENCES users(id), data TEXT NOT NULL, updated REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reads (
                    user_id TEXT NOT NULL REFERENCES users(id), peer_id TEXT NOT NULL REFERENCES users(id),
                    last_read_id INTEGER NOT NULL, PRIMARY KEY (user_id, peer_id)
                );
            """)
            # Older databases can require a role on insert. Leave those columns in place.
            self._legacy_users = any(row["name"] == "role" for row in db.execute("PRAGMA table_info(users)"))
            self._legacy_sessions = any(row["name"] == "role" for row in db.execute("PRAGMA table_info(sessions)"))
        self._touched = {}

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

    def register(self, username, password, display_name, client="local"):
        username = normalize_username(username)
        if not isinstance(password, str) or not 10 <= len(password) <= 128:
            raise AccountError("Choose a password with 10–128 characters.")
        if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 60:
            raise AccountError("Enter a display name with 1–60 characters.")
        self._throttle([("register:" + client, 10)])
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PASSWORD_ITERATIONS).hex()
        user_id = uuid.uuid4().hex
        values = (user_id, username, display_name.strip(), salt, digest, time.time())
        try:
            with self.connection() as db:
                if self._legacy_users:
                    db.execute("INSERT INTO users(id,username,display_name,salt,password_hash,created,role) VALUES (?,?,?,?,?,?,'sender')", values)
                else:
                    db.execute("INSERT INTO users(id,username,display_name,salt,password_hash,created) VALUES (?,?,?,?,?,?)", values)
        except sqlite3.IntegrityError as error:
            raise AccountError("That username is taken. Choose another.", 409) from error
        return self._new_session(user_id)

    def login(self, username, password, client="local"):
        try:
            username = normalize_username(username)
        except AccountError:
            username = ""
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
        return self._new_session(row["id"])

    def _new_session(self, user_id):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        values = (hashlib.sha256(token.encode()).hexdigest(), user_id, csrf, time.time() + SESSION_SECONDS)
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (time.time(),))
            if self._legacy_sessions:
                db.execute("INSERT INTO sessions(token_hash,user_id,csrf,expires,role) VALUES (?,?,?,?,'sender')", values)
            else:
                db.execute("INSERT INTO sessions(token_hash,user_id,csrf,expires) VALUES (?,?,?,?)", values)
        return token, self.session(token)

    def session(self, token):
        if not isinstance(token, str) or len(token) != 43:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.connection() as db:
            row = db.execute("SELECT u.id,u.username,u.display_name,s.csrf FROM sessions s JOIN users u ON u.id=s.user_id WHERE token_hash=? AND expires>?", (digest, time.time())).fetchone()
        if not row:
            return None
        return {"user": public_user(row), "csrf": row["csrf"]}

    def logout(self, token):
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    # ------------------------------------------------------------ learning progress

    PROGRESS_KEYS = {"lessons", "course_passed", "quiz_score", "tour_done"}

    def get_progress(self, user_id):
        with self.connection() as db:
            row = db.execute("SELECT data FROM progress WHERE user_id=?", (user_id,)).fetchone()
        return json.loads(row["data"]) if row else {}

    def set_progress(self, user_id, update):
        """Merge a small progress update: completed lessons, quiz result, tour state."""
        if not isinstance(update, dict) or not update or set(update) - self.PROGRESS_KEYS:
            raise AccountError("Send lessons, course_passed, quiz_score, or tour_done.")
        lessons = update.get("lessons")
        if lessons is not None and (not isinstance(lessons, list) or len(lessons) > 30 or
                                    not all(isinstance(item, str) and re.fullmatch(r"[a-z0-9-]{1,32}", item) for item in lessons)):
            raise AccountError("Lessons must be a short list of lesson ids.")
        for flag in ("course_passed", "tour_done"):
            if flag in update and not isinstance(update[flag], bool):
                raise AccountError(f"{flag} must be true or false.")
        score = update.get("quiz_score")
        if score is not None and (not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 100):
            raise AccountError("quiz_score must be a whole number from 0 to 100.")
        current = self.get_progress(user_id)
        if lessons is not None:
            update = {**update, "lessons": sorted(set(current.get("lessons", [])) | set(lessons))}
        if current.get("course_passed"):
            update.pop("course_passed", None)  # passing is permanent
        merged = {**current, **update}
        with self.connection() as db:
            db.execute("INSERT INTO progress(user_id,data,updated) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated=excluded.updated",
                       (user_id, json.dumps(merged, sort_keys=True), time.time()))
        return merged

    # ------------------------------------------------------------ presence, typing, reads

    def touch(self, user_id):
        """Record that a signed-in user is active. Writes at most every TOUCH_INTERVAL seconds."""
        now = time.time()
        if now - self._touched.get(user_id, 0) < TOUCH_INTERVAL:
            return
        self._touched[user_id] = now
        with self.connection() as db:
            db.execute("INSERT INTO presence(user_id,last_seen) VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET last_seen=excluded.last_seen", (user_id, now))

    def set_typing(self, user_id, peer_id, active):
        if not isinstance(peer_id, str) or peer_id == user_id:
            raise AccountError("Choose another user.")
        now = time.time()
        self._touched[user_id] = now
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM users WHERE id=?", (peer_id,)).fetchone():
                raise AccountError("User not found.", 404)
            db.execute("""INSERT INTO presence(user_id,last_seen,typing_to,typing_until) VALUES (?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET last_seen=excluded.last_seen, typing_to=excluded.typing_to, typing_until=excluded.typing_until""",
                       (user_id, now, peer_id if active else None, now + TYPING_SECONDS if active else 0))

    def mark_read(self, user_id, peer_id, last_id):
        if not isinstance(peer_id, str) or peer_id == user_id:
            raise AccountError("Choose another user.")
        if not isinstance(last_id, int) or isinstance(last_id, bool) or last_id < 0:
            raise AccountError("Invalid message cursor.")
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM users WHERE id=?", (peer_id,)).fetchone():
                raise AccountError("User not found.", 404)
            db.execute("""INSERT INTO reads(user_id,peer_id,last_read_id) VALUES (?,?,?)
                ON CONFLICT(user_id,peer_id) DO UPDATE SET last_read_id=MAX(last_read_id, excluded.last_read_id)""", (user_id, peer_id, last_id))

    @staticmethod
    def _online(last_seen, now):
        return last_seen is not None and now - last_seen <= ONLINE_SECONDS

    def status(self, user_id, peer_id):
        """What one participant can see about the other: presence, typing, and read position."""
        if not isinstance(peer_id, str) or peer_id == user_id:
            raise AccountError("Choose another user.")
        now = time.time()
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM users WHERE id=?", (peer_id,)).fetchone():
                raise AccountError("User not found.", 404)
            presence = db.execute("SELECT last_seen,typing_to,typing_until FROM presence WHERE user_id=?", (peer_id,)).fetchone()
            read = db.execute("SELECT last_read_id FROM reads WHERE user_id=? AND peer_id=?", (peer_id, user_id)).fetchone()
        last_seen = presence["last_seen"] if presence else None
        return {
            "online": self._online(last_seen, now),
            "last_seen": timestamp(last_seen) if last_seen else None,
            "typing": bool(presence and presence["typing_to"] == user_id and presence["typing_until"] > now),
            "peer_read_id": read["last_read_id"] if read else 0,
        }

    def directory(self, user_id):
        """Everyone else on this server, online first, with unread counts for this user."""
        now = time.time()
        with self.connection() as db:
            rows = db.execute("""
                SELECT u.id,u.username,u.display_name,p.last_seen,
                    (SELECT COUNT(*) FROM messages m WHERE m.sender_id=u.id AND m.recipient_id=?
                        AND m.id > COALESCE((SELECT last_read_id FROM reads r WHERE r.user_id=? AND r.peer_id=u.id), 0)) AS unread
                FROM users u LEFT JOIN presence p ON p.user_id=u.id
                WHERE u.id != ? ORDER BY u.username LIMIT 200
            """, (user_id, user_id, user_id)).fetchall()
        people = [{**public_user(row), "online": self._online(row["last_seen"], now),
                   "last_seen": timestamp(row["last_seen"]) if row["last_seen"] else None, "unread": row["unread"]} for row in rows]
        people.sort(key=lambda person: (not person["online"], person["display_name"].lower()))
        return people

    def gallery(self, user_id):
        """Image attachments this user sent or received, newest first."""
        with self.connection() as db:
            rows = db.execute("""
                SELECT m.id,m.sender_id,m.recipient_id,m.body,m.file_name,m.mime,LENGTH(m.file_data) AS file_size,m.created,
                    u.id AS peer_id,u.username AS peer_username,u.display_name AS peer_display_name
                FROM messages m JOIN users u ON u.id = CASE WHEN m.sender_id=? THEN m.recipient_id ELSE m.sender_id END
                WHERE (m.sender_id=? OR m.recipient_id=?) AND m.mime LIKE 'image/%'
                ORDER BY m.id DESC LIMIT 200
            """, (user_id, user_id, user_id)).fetchall()
        return [{**self._message(row), "direction": "sent" if row["sender_id"] == user_id else "received",
                 "peer": {"id": row["peer_id"], "username": row["peer_username"], "display_name": row["peer_display_name"]}}
                for row in rows]

    def people(self, user_id, query):
        if not isinstance(query, str) or not re.fullmatch(r"[a-zA-Z0-9_]{2,24}", query):
            raise AccountError("Search by at least two username characters.")
        escaped = query.lower().replace("_", "!_") + "%"
        with self.connection() as db:
            rows = db.execute("SELECT id,username,display_name FROM users WHERE id!=? AND username LIKE ? ESCAPE '!' ORDER BY username LIMIT 20", (user_id, escaped)).fetchall()
        return [public_user(row) for row in rows]

    def conversations(self, user_id):
        with self.connection() as db:
            rows = db.execute("""
                SELECT u.id,u.username,u.display_name,m.id AS message_id,m.body,m.file_name,m.created
                FROM messages m JOIN (
                    SELECT CASE WHEN sender_id=? THEN recipient_id ELSE sender_id END AS peer, MAX(id) AS last_id
                    FROM messages WHERE sender_id=? OR recipient_id=? GROUP BY peer
                ) latest ON m.id=latest.last_id JOIN users u ON u.id=latest.peer
                ORDER BY m.id DESC LIMIT 50
            """, (user_id, user_id, user_id)).fetchall()
        unread = {person["id"]: person for person in self.directory(user_id)}
        return [{"user": public_user(row), "last_message_id": row["message_id"],
                 "preview": row["body"][:90] or row["file_name"], "created_at": timestamp(row["created"]),
                 "unread": unread.get(row["id"], {}).get("unread", 0), "online": unread.get(row["id"], {}).get("online", False)}
                for row in rows]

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
