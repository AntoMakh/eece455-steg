"""HTTP contracts for the diffusion noise-channel routes; no model weights are downloaded."""

from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request

from relay_accounts import AccountStore

try:
    import torch
except ImportError:  # the diffusion extra is optional
    torch = None


class DiffusionHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "web" / "server.py"
        spec = importlib.util.spec_from_file_location("diffusion_test_server", path)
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
        for role in ("sender", "receiver"):
            client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
            status, data = cls.call(client, "/api/account/register", {
                "username": "diffusion_" + role, "display_name": role, "password": "example-password-123", "role": role,
            })
            if status != 201:
                raise RuntimeError(data)
            cls.clients[role] = (client, data["csrf"])

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.directory.cleanup()

    @classmethod
    def call(cls, client, path, data, csrf=None):
        headers = {"X-Lackrypt-Client": "web", "Content-Type": "application/json"}
        if csrf:
            headers["X-CSRF-Token"] = csrf
        request = Request(cls.base + path, data=json.dumps(data).encode(), headers=headers)
        try:
            response = client.open(request, timeout=120)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read())

    def as_role(self, role, path, data):
        client, csrf = self.clients[role]
        return self.call(client, path, data, csrf)

    def test_routes_follow_the_session_role(self):
        self.assertEqual(self.as_role("receiver", "/api/diffusion/hide", {"message": "x"})[0], 403)
        self.assertEqual(self.as_role("receiver", "/api/layered/hide", {"message": "x"})[0], 403)
        self.assertEqual(self.as_role("sender", "/api/diffusion/reveal", {})[0], 403)
        self.assertNotEqual(self.as_role("sender", "/api/diffusion/detect", {})[0], 403)
        self.assertNotEqual(self.as_role("receiver", "/api/diffusion/detect", {})[0], 403)

    def test_invalid_requests_fail_before_using_the_model(self):
        status, data = self.as_role("sender", "/api/diffusion/hide", {"message": "x" * 24})
        self.assertEqual(status, 422)
        self.assertIn("23", data["error"])
        self.assertEqual(self.as_role("sender", "/api/diffusion/hide", {"message": ""})[0], 422)
        self.assertEqual(self.as_role("sender", "/api/diffusion/hide", {"message": "x", "seed": 1})[0], 422)
        self.assertEqual(self.as_role("receiver", "/api/diffusion/reveal", {"image": "", "key": "zz"})[0], 422)

    @unittest.skipIf(torch is None, "PyTorch is not installed")
    def test_hide_reveal_and_detect_over_http(self):
        from test_diffusion_noise_stego import analytic_model
        from diffusion_channel import noise_stego

        with patch.object(noise_stego, "_pretrained_model", return_value=analytic_model()):
            status, hidden = self.as_role("sender", "/api/diffusion/hide", {"message": "meet at noon"})
            self.assertEqual(status, 200, hidden)
            self.assertEqual(len(hidden["key"]), 64)
            self.assertEqual(hidden["metadata"]["output_size"], [512, 512])

            status, revealed = self.as_role("receiver", "/api/diffusion/reveal", {"image": hidden["image"], "key": hidden["key"]})
            self.assertEqual((status, revealed), (200, {"message": "meet at noon", "method": "diffusion"}))

            status, failed = self.as_role("receiver", "/api/diffusion/reveal", {"image": hidden["image"], "key": "ab" * 32})
            self.assertEqual(status, 422)
            self.assertIn("No message for this key", failed["error"])

            status, report = self.as_role("receiver", "/api/diffusion/detect", {"image": hidden["image"]})
            self.assertEqual(status, 200)
            self.assertIsNone(report["keyed"])
            status, report = self.as_role("sender", "/api/diffusion/detect", {"image": hidden["image"], "key": hidden["key"]})
            self.assertTrue(report["keyed"]["message_found"])

    @unittest.skipIf(torch is None, "PyTorch is not installed")
    def test_layered_hide_reveals_through_the_same_receiver_route(self):
        from test_diffusion_noise_stego import analytic_model
        from diffusion_channel import noise_stego

        message = "A longer note than the noise channel alone can hold, carried by Fourier under a hidden session key."
        with patch.object(noise_stego, "_pretrained_model", return_value=analytic_model()):
            status, hidden = self.as_role("sender", "/api/layered/hide", {"message": message})
            self.assertEqual(status, 200, hidden)
            self.assertEqual(hidden["metadata"]["method"], "diffusion-noise+fourier")
            status, revealed = self.as_role("receiver", "/api/diffusion/reveal", {"image": hidden["image"], "key": hidden["key"]})
            self.assertEqual((status, revealed), (200, {"message": message, "method": "diffusion+fourier"}))
        self.assertEqual(self.as_role("sender", "/api/layered/hide", {"message": "x" * 130})[0], 422)
