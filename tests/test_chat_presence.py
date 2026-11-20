"""Presence, typing, read receipts, the people directory, and the image gallery."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import relay_accounts
from relay_accounts import AccountError, AccountStore

PNG = b"\x89PNG\r\n\x1a\n" + bytes(16)


class PresenceStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = AccountStore(Path(self.directory.name) / "chat.sqlite3")
        _, self.alice = self.store.register("alice", "correct horse battery", "Alice")
        _, self.bob = self.store.register("bob", "bob-password-123", "Bob")
        _, self.carol = self.store.register("carol", "carol-password-1", "Carol")
        self.a, self.b, self.c = (s["user"]["id"] for s in (self.alice, self.bob, self.carol))

    def test_presence_goes_online_and_expires(self):
        self.assertFalse(self.store.status(self.a, self.b)["online"])
        self.store.touch(self.b)
        self.assertTrue(self.store.status(self.a, self.b)["online"])
        with patch.object(relay_accounts.time, "time", return_value=relay_accounts.time.time() + 120):
            self.assertFalse(self.store.status(self.a, self.b)["online"])

    def test_typing_is_only_visible_to_the_recipient_and_expires(self):
        self.store.set_typing(self.b, self.a, True)
        self.assertTrue(self.store.status(self.a, self.b)["typing"])
        self.assertFalse(self.store.status(self.c, self.b)["typing"])
        self.store.set_typing(self.b, self.a, False)
        self.assertFalse(self.store.status(self.a, self.b)["typing"])
        self.store.set_typing(self.b, self.a, True)
        with patch.object(relay_accounts.time, "time", return_value=relay_accounts.time.time() + 30):
            self.assertFalse(self.store.status(self.a, self.b)["typing"])

    def test_unread_counts_and_read_receipts(self):
        first = self.store.send(self.b, self.a, "hello")
        second = self.store.send(self.b, self.a, "are you there?")
        people = {p["username"]: p for p in self.store.directory(self.a)}
        self.assertEqual(people["bob"]["unread"], 2)
        self.assertEqual(self.store.conversations(self.a)[0]["unread"], 2)
        self.store.mark_read(self.a, self.b, first["id"])
        self.assertEqual({p["username"]: p for p in self.store.directory(self.a)}["bob"]["unread"], 1)
        self.store.mark_read(self.a, self.b, second["id"])
        self.store.mark_read(self.a, self.b, first["id"])  # never moves backwards
        self.assertEqual(self.store.status(self.b, self.a)["peer_read_id"], second["id"])
        self.assertEqual({p["username"]: p for p in self.store.directory(self.a)}["bob"]["unread"], 0)

    def test_directory_lists_everyone_else_online_first(self):
        self.store.touch(self.c)
        names = [p["username"] for p in self.store.directory(self.a)]
        self.assertEqual(names, ["carol", "bob"])
        self.assertNotIn("alice", names)

    def test_gallery_holds_sent_and_received_images_only(self):
        self.store.send(self.a, self.b, "", ("cover.png", "image/png", PNG))
        self.store.send(self.b, self.a, "", ("reply.png", "image/png", PNG))
        self.store.send(self.b, self.a, "", ("note.txt", "text/plain", b"hi"))
        self.store.send(self.b, self.c, "", ("private.png", "image/png", PNG))
        images = self.store.gallery(self.a)
        self.assertEqual([(i["attachment"]["name"], i["direction"], i["peer"]["username"]) for i in images],
                         [("reply.png", "received", "bob"), ("cover.png", "sent", "bob")])

    def test_invalid_requests_are_rejected(self):
        with self.assertRaises(AccountError):
            self.store.set_typing(self.a, self.a, True)
        with self.assertRaises(AccountError):
            self.store.mark_read(self.a, self.b, -1)
        with self.assertRaises(AccountError):
            self.store.status(self.a, "missing")


class PresenceHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        import threading
        from http.cookiejar import CookieJar
        from http.server import ThreadingHTTPServer
        from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler

        path = Path(__file__).resolve().parents[1] / "web" / "server.py"
        spec = importlib.util.spec_from_file_location("presence_test_server", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.directory = tempfile.TemporaryDirectory()

        class Handler(module.RelayHandler):
            accounts = AccountStore(Path(cls.directory.name) / "http.sqlite3")

            def log_message(self, *args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = "http://127.0.0.1:" + str(cls.server.server_port)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.clients = {}
        for name in ("ana", "ben"):
            client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
            status, data = cls.call(client, "/api/account/register", {"username": name, "display_name": name.title(), "password": "example-password-123"})
            assert status == 201, data
            cls.clients[name] = (client, data["csrf"], data["user"]["id"])

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.directory.cleanup()

    @classmethod
    def call(cls, client, path, data=None, csrf=None):
        import json
        from urllib.error import HTTPError
        from urllib.request import Request

        headers = {"X-Lackrypt-Client": "web"}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        if csrf:
            headers["X-CSRF-Token"] = csrf
        try:
            response = client.open(Request(cls.base + path, data=body, headers=headers), timeout=30)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read())

    def test_typing_read_status_directory_and_gallery_over_http(self):
        ana, ana_csrf, ana_id = self.clients["ana"]
        ben, ben_csrf, ben_id = self.clients["ben"]
        self.assertEqual(self.call(ben, "/api/chat/typing", {"recipient_id": ana_id, "active": True}, ben_csrf)[0], 200)
        status, info = self.call(ana, "/api/chat/status?with=" + ben_id)
        self.assertEqual(status, 200)
        self.assertTrue(info["typing"])
        self.assertTrue(info["online"])
        status, sent = self.call(ben, "/api/chat/send", {"recipient_id": ana_id, "text": "hi"}, ben_csrf)
        self.assertEqual(status, 201)
        people = self.call(ana, "/api/chat/directory")[1]["people"]
        self.assertEqual(people[0]["unread"], 1)
        self.assertEqual(self.call(ana, "/api/chat/read", {"peer_id": ben_id, "last_id": sent["message"]["id"]}, ana_csrf)[0], 200)
        self.assertEqual(self.call(ben, "/api/chat/status?with=" + ana_id)[1]["peer_read_id"], sent["message"]["id"])
        self.assertEqual(self.call(ana, "/api/chat/gallery")[1], {"images": []})

    def test_new_routes_require_csrf_and_valid_input(self):
        ana, ana_csrf, ana_id = self.clients["ana"]
        self.assertEqual(self.call(ana, "/api/chat/typing", {"recipient_id": ana_id})[0], 403)
        self.assertEqual(self.call(ana, "/api/chat/read", {"peer_id": "missing", "last_id": 1}, ana_csrf)[0], 404)
        self.assertEqual(self.call(ana, "/api/chat/status?with=" + ana_id)[0], 400)


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = AccountStore(Path(self.directory.name) / "progress.sqlite3")
        _, session = self.store.register("dana", "correct horse battery", "Dana")
        self.user = session["user"]["id"]

    def test_progress_merges_lessons_and_keeps_a_pass(self):
        self.assertEqual(self.store.get_progress(self.user), {})
        self.store.set_progress(self.user, {"lessons": ["intro", "pixels"]})
        self.store.set_progress(self.user, {"lessons": ["lsb"]})
        merged = self.store.set_progress(self.user, {"course_passed": True, "quiz_score": 88})
        self.assertEqual(merged["lessons"], ["intro", "lsb", "pixels"])
        self.assertTrue(self.store.set_progress(self.user, {"course_passed": False})["course_passed"])

    def test_progress_validation(self):
        for bad in [{}, {"admin": True}, {"lessons": "intro"}, {"lessons": ["../x"]}, {"course_passed": "yes"}, {"quiz_score": 101}]:
            with self.subTest(update=bad), self.assertRaises(AccountError):
                self.store.set_progress(self.user, bad)
