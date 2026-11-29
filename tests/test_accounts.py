"""Accounts and conversation isolation, including actual HTTP encrypted delivery."""

import base64
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
import importlib.util
import io
import json
import sqlite3
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request

import numpy as np
from PIL import Image

from relay_accounts import AccountError, AccountStore


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = AccountStore(Path(self.directory.name) / "accounts.sqlite3")
        self.token, self.alice = self.store.register("alice", "correct horse battery", "Alice")
        _, self.bob = self.store.register("bob", "bob-password-123", "Bob")

    def test_passwords_are_salted_and_sessions_are_revocable(self):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM users WHERE username='alice'").fetchone()
            self.assertNotEqual(row["password_hash"], "correct horse battery")
            self.assertEqual(len(row["salt"]), 32)
            token_hash = db.execute("SELECT token_hash FROM sessions WHERE user_id=?", (row["id"],)).fetchone()[0]
            self.assertNotEqual(token_hash, self.token)
        self.assertIsNotNone(self.store.session(self.token))
        self.store.logout(self.token)
        self.assertIsNone(self.store.session(self.token))

    def test_case_insensitive_login_and_expiry(self):
        token, session = self.store.login("ALICE", "correct horse battery")
        self.assertEqual(session["user"]["username"], "alice")
        self.assertNotIn("role", session["user"])
        self.assertNotIn("password_hash", session["user"])
        with self.store.connection() as db:
            db.execute("UPDATE sessions SET expires=?", (time.time() - 1,))
        self.assertIsNone(self.store.session(token))

    def test_invalid_logins_and_signup_validation(self):
        for username, password in (("alice", "incorrect"), ("unknown", "incorrect")):
            with self.assertRaisesRegex(AccountError, "Username or password is incorrect"):
                self.store.login(username, password)
        with self.assertRaises(AccountError):
            self.store.register("ALICE", "another-password", "Alice")
        with self.assertRaises(AccountError):
            self.store.register("new_name", "short", "A")

    def test_login_throttle(self):
        for _ in range(8):
            with self.assertRaises(AccountError):
                self.store.login("nobody", "bad-password")
        with self.assertRaises(AccountError) as caught:
            self.store.login("nobody", "bad-password")
        self.assertEqual(caught.exception.status, 429)

    def test_legacy_databases_keep_accounts_and_sessions(self):
        with self.store.connection() as db:
            users = [tuple(row) + ("receiver",) for row in db.execute("SELECT * FROM users")]
            sessions = [tuple(row) for row in db.execute("SELECT token_hash,user_id,csrf,expires FROM sessions")]
        for session_role in (False, True):
            with self.subTest(session_role=session_role):
                path = Path(self.directory.name) / f"legacy-{session_role}.sqlite3"
                db = sqlite3.connect(path)
                with db:
                    db.execute("""CREATE TABLE users(id TEXT PRIMARY KEY,username TEXT UNIQUE,
                                  display_name TEXT,salt TEXT,password_hash TEXT,created REAL,role TEXT NOT NULL)""")
                    db.execute("CREATE TABLE sessions(token_hash TEXT PRIMARY KEY,user_id TEXT,csrf TEXT,expires REAL)")
                    db.executemany("INSERT INTO users VALUES (?,?,?,?,?,?,?)", users)
                    db.executemany("INSERT INTO sessions VALUES (?,?,?,?)", sessions)
                    if session_role:
                        db.execute("ALTER TABLE sessions ADD COLUMN role TEXT NOT NULL DEFAULT 'receiver'")
                db.close()
                upgraded = AccountStore(path)
                self.assertEqual(upgraded.session(self.token), self.alice)
                _, signed_in = upgraded.login("alice", "correct horse battery")
                self.assertEqual(signed_in["user"], self.alice["user"])
                token, registered = upgraded.register("new_user", "new-password-123", "New User")
                self.assertEqual(upgraded.session(token), registered)

    def test_thread_and_attachment_access_is_participant_only(self):
        alice, bob = self.alice["user"]["id"], self.bob["user"]["id"]
        message = self.store.send(alice, bob, "Private caption", ("carrier.png", "image/png", b"fixture"))
        self.assertEqual(self.store.thread(bob, alice)["messages"][0]["text"], "Private caption")
        self.assertEqual(self.store.attachment(bob, message["id"])[2], b"fixture")
        _, third = self.store.register("third", "third-password-123", "Third")
        third_id = third["user"]["id"]
        self.assertEqual(self.store.thread(third_id, alice)["messages"], [])
        with self.assertRaises(AccountError):
            self.store.attachment(third_id, message["id"])
        self.assertEqual(self.store.conversations(third_id), [])

    def test_bidirectional_pagination_and_conversation_previews(self):
        alice, bob = self.alice["user"]["id"], self.bob["user"]["id"]
        # Seed historical rows directly to test paging without bypassing the send rate limit.
        with self.store.connection() as db:
            db.executemany("INSERT INTO messages(sender_id,recipient_id,body,created) VALUES (?,?,?,?)",
                           [(alice, bob, str(index), time.time()) for index in range(205)])
        latest = self.store.thread(bob, alice)
        self.assertEqual(len(latest["messages"]), 100)
        self.assertTrue(latest["has_more"])
        older = self.store.thread(bob, alice, before=latest["messages"][0]["id"])
        self.assertEqual(len(older["messages"]), 100)
        first = self.store.thread(bob, alice, after=0)
        second = self.store.thread(bob, alice, after=first["messages"][-1]["id"])
        last = self.store.thread(bob, alice, after=second["messages"][-1]["id"])
        ids = [message["id"] for result in (first, second, last) for message in result["messages"]]
        self.assertEqual(len(set(ids)), 205)
        self.assertEqual(self.store.conversations(bob)[0]["preview"], "204")


class AccountHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "web" / "server.py"
        spec = importlib.util.spec_from_file_location("account_test_server", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.module = module
        cls.directory = tempfile.TemporaryDirectory()

        class Handler(module.RelayHandler):
            accounts = AccountStore(Path(cls.directory.name) / "http.sqlite3")

            def log_message(self, *args):
                pass

        cls.handler = Handler
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = "http://127.0.0.1:" + str(cls.server.server_port)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.clients = {}
        for username in ("sender", "receiver", "outsider"):
            client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
            status, data, headers = cls.call(client, "/api/account/register", {"username": username, "display_name": username.title(), "password": "example-password-123"})
            if status != 201:
                raise RuntimeError(data)
            cls.clients[username] = (client, data)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.directory.cleanup()

    @classmethod
    def call(cls, client, path, data=None, csrf=None, extra=None, raw=False):
        headers = {"X-Lackrypt-Client": "web"}
        if csrf is not None:
            headers["X-CSRF-Token"] = csrf
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode("utf-8")
        headers.update(extra or {})
        request = Request(cls.base + path, data=body, headers=headers)
        try:
            response = client.open(request, timeout=60)
        except HTTPError as error:
            response = error
        with response:
            content = response.read()
            return response.status, content if raw else json.loads(content), response.headers

    def test_authentication_csrf_origin_and_cookie_flags(self):
        anonymous = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        self.assertEqual(self.call(anonymous, "/api/chat/conversations")[0], 401)
        self.assertEqual(self.call(anonymous, "/api/image/analyze", {"image": "bad"})[0], 401)
        client, session = self.clients["sender"]
        self.assertEqual(self.call(client, "/api/chat/send", {"recipient_id": "unknown", "text": "x"})[0], 403)
        self.assertEqual(self.call(client, "/api/text/hide", {}, session["csrf"], {"Origin": "https://unrelated.example"})[0], 403)
        self.assertEqual(self.call(client, "/api/account/me")[1]["user"]["username"], "sender")
        status, _, headers = self.call(anonymous, "/api/account/login", {"username": "sender", "password": "example-password-123"})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])

    def test_residual_candidate_scores_pixels_through_authenticated_image_api(self):
        from image_analysis import registry
        from image_analysis.train_residual import model_score

        rgb = np.random.default_rng(459).integers(10, 240, (160, 160, 3), dtype=np.uint8)
        stream = io.BytesIO()
        Image.fromarray(rgb).save(stream, format="PNG")
        client, session = self.clients["sender"]
        data = {"image": base64.b64encode(stream.getvalue()).decode("ascii")}
        status, result, _ = self.call(client, "/api/image/analyze", data, session["csrf"])
        self.assertEqual(status, 200)
        self.assertTrue({"formats", "statistics", "learned", "detectors"} <= result["details"].keys())
        candidate = result["details"]["detectors"]["lsb_residual"]
        settings = json.loads(registry.SETTINGS.read_text())["lsb_residual"]
        model = json.loads((registry.RESOURCES / settings["model"]).read_text())
        _, features = registry._lsb(rgb, {})
        self.assertAlmostEqual(candidate["score"], model_score(model, features["residual"]), places=12)
        self.assertEqual(candidate["threshold"], model["threshold"])
        self.assertEqual(len(candidate["details"]["features"]), 183)
        self.assertEqual(candidate["details"]["status"], "experimental")
        self.assertIn("benchmark", candidate["details"])
        self.assertEqual(self.call(client, "/api/image/analyze", {**data, "key": "unneeded"}, session["csrf"])[0], 422)

    def test_configured_network_origins_keep_host_and_csrf_checks(self):
        client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        public = "https://demo.example.com"
        with patch.object(self.server, "allowed_origins", {self.base, public}, create=True):
            status, _, headers = self.call(client, "/api/account/login", {
                "username": "sender", "password": "example-password-123",
            }, extra={"Host": "demo.example.com", "Origin": public})
            self.assertEqual(status, 200)
            self.assertIn("; Secure", headers["Set-Cookie"])
            self.assertEqual(self.call(client, "/api/account/me", extra={
                "Host": "unconfigured.example.com", "Origin": "https://unconfigured.example.com",
            })[0], 403)
            self.assertEqual(self.call(client, "/api/account/me", extra={
                "Host": "demo.example.com", "Origin": self.base,
            })[0], 403)

    def test_lan_certificate_preserves_trust_until_addresses_change(self):
        from cryptography import x509

        with tempfile.TemporaryDirectory() as directory:
            cert, key = self.module.lan_certificate(Path(directory), ["192.168.1.9"])
            original_cert, original_key = cert.read_bytes(), key.read_bytes()
            self.module.lan_certificate(Path(directory), ["192.168.1.9"])
            self.assertEqual(cert.read_bytes(), original_cert)
            self.assertEqual(key.read_bytes(), original_key)
            self.module.lan_certificate(Path(directory), ["192.168.2.9"])
            updated = x509.load_pem_x509_certificate(cert.read_bytes())
            names = updated.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertIn("192.168.2.9", [str(value) for value in names.get_values_for_type(x509.IPAddress)])
            self.assertNotEqual(cert.read_bytes(), original_cert)

    def test_png_delivery_preserves_bytes_and_recovers_secret(self):
        sender, sender_session = self.clients["sender"]
        receiver, receiver_session = self.clients["receiver"]
        outsider, outsider_session = self.clients["outsider"]
        stream = io.BytesIO()
        Image.fromarray(np.random.default_rng(812).integers(15, 240, (512, 512, 3), dtype=np.uint8)).save(stream, format="PNG")
        status, hidden, _ = self.call(sender, "/api/fourier/hide", {"image": base64.b64encode(stream.getvalue()).decode(), "message": "A private account-to-account secret"}, sender_session["csrf"])
        self.assertEqual(status, 200, hidden)
        status, result, _ = self.call(sender, "/api/chat/send", {"recipient_id": receiver_session["user"]["id"], "text": "Here is the encrypted carrier.", "attachment": {"name": "carrier.png", "data": hidden["image"]}}, sender_session["csrf"])
        self.assertEqual(status, 201, result)
        message = result["message"]
        url = message["attachment"]["url"]
        status, original, _ = self.call(receiver, url, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(original, base64.b64decode(hidden["image"]))
        status, recovered, _ = self.call(receiver, "/api/fourier/recover", {"image": base64.b64encode(original).decode(), "key": hidden["key"]}, receiver_session["csrf"])
        self.assertEqual(status, 200, recovered)
        self.assertEqual(recovered["message"], "A private account-to-account secret")
        self.assertEqual(self.call(outsider, url)[0], 404)
        self.assertEqual(self.call(build_opener(ProxyHandler({})), url)[0], 401)
        status, thread, _ = self.call(outsider, "/api/chat/messages?with=" + sender_session["user"]["id"])
        self.assertEqual(status, 200)
        self.assertEqual(thread["messages"], [])
        _, received, _ = self.call(receiver, "/api/chat/messages?with=" + sender_session["user"]["id"])
        self.assertEqual(received["messages"][-1]["id"], message["id"])
        self.assertNotIn("key", received["messages"][-1])

    def test_invalid_files_and_message_validation(self):
        client, session = self.clients["sender"]
        recipient = self.clients["receiver"][1]["user"]["id"]
        for data in ({"text": "x" * 4001}, {"text": ""}, {"text": "\ud800"}, {"attachment": {"name": "bad.png", "data": "YmFk"}}, {"attachment": {"name": "bad.txt", "data": "/w=="}}, {"attachment": {"name": "../bad.txt", "data": "b2s="}}):
            with self.subTest(data=str(data)[:45]):
                status, _, _ = self.call(client, "/api/chat/send", {"recipient_id": recipient, **data}, session["csrf"])
                self.assertEqual(status, 400)

    def test_text_carrier_delivery_preserves_invisible_characters(self):
        sender, sender_session = self.clients["sender"]
        receiver, receiver_session = self.clients["receiver"]
        status, hidden, _ = self.call(sender, "/api/text/hide", {"cover": "We will meet in the library after the lecture.", "message": "A private TXT delivery"}, sender_session["csrf"])
        self.assertEqual(status, 200, hidden)
        raw = hidden["text"].encode("utf-8")
        status, result, _ = self.call(sender, "/api/chat/send", {"recipient_id": receiver_session["user"]["id"], "text": "", "attachment": {"name": "message.txt", "data": base64.b64encode(raw).decode()}}, sender_session["csrf"])
        self.assertEqual(status, 201, result)
        status, delivered, _ = self.call(receiver, result["message"]["attachment"]["url"], raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(delivered, raw)
        status, recovered, _ = self.call(receiver, "/api/text/recover", {"text": delivered.decode("utf-8"), "key": hidden["key"]}, receiver_session["csrf"])
        self.assertEqual(status, 200, recovered)
        self.assertEqual(recovered["message"], "A private TXT delivery")

    def test_search_and_logout(self):
        client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        _, session, _ = self.call(client, "/api/account/login", {"username": "outsider", "password": "example-password-123"})
        self.assertEqual(session["user"]["username"], "outsider")
        _, result, _ = self.call(client, "/api/chat/people?q=rece")
        self.assertEqual(result["users"][0]["username"], "receiver")
        self.assertEqual(self.call(client, "/api/account/logout", {}, session["csrf"])[0], 200)
        self.assertFalse(self.call(client, "/api/account/me")[1]["authenticated"])
        self.assertEqual(self.call(client, "/api/chat/conversations")[0], 401)

    def test_login_page_and_protected_workspace_are_separate(self):
        anonymous = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        with anonymous.open(self.base + "/app", timeout=15) as response:
            self.assertEqual(response.geturl(), self.base + "/login")
            html = response.read().decode("utf-8")
        self.assertIn('id="account-form"', html)
        self.assertNotIn('name="account-role"', html)
        self.assertNotIn('id="hide-panel"', html)
        client, _ = self.clients["sender"]
        with client.open(self.base + "/app", timeout=15) as response:
            html = response.read().decode("utf-8")
        self.assertIn('id="hide-panel"', html)
        self.assertIn('id="recover-panel"', html)
        self.assertNotIn('id="account-form"', html)

    def test_same_session_can_hide_and_recover(self):
        client, session = self.clients["sender"]
        message = "One account can use both tools."
        status, hidden, _ = self.call(client, "/api/text/hide", {"cover": "An ordinary text file.", "message": message}, session["csrf"])
        self.assertEqual(status, 200, hidden)
        status, recovered, _ = self.call(client, "/api/text/recover", hidden, session["csrf"])
        self.assertEqual(status, 200, recovered)
        self.assertEqual(recovered["message"], message)

    def test_legacy_role_field_in_login_does_not_limit_the_session(self):
        other = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        status, session, _ = self.call(other, "/api/account/login", {"username": "sender", "password": "example-password-123", "role": "receiver"})
        self.assertEqual(status, 200, session)
        self.assertNotIn("role", session["user"])
        status, hidden, _ = self.call(other, "/api/text/hide", {"cover": "An ordinary text file.", "message": "Hello"}, session["csrf"])
        self.assertEqual(status, 200, hidden)

    def test_people_search_ignores_legacy_role_filter_and_excludes_self(self):
        sender, _ = self.clients["sender"]
        _, found, _ = self.call(sender, "/api/chat/people?q=rece&role=sender")
        self.assertEqual(found["users"][0]["username"], "receiver")
        _, none, _ = self.call(sender, "/api/chat/people?q=send")
        self.assertEqual(none["users"], [])


if __name__ == "__main__":
    unittest.main()
