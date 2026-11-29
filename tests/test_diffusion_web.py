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
        # Accounts share one workspace: "sender" and "receiver" are just two users.
        for name in ("sender", "receiver"):
            client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
            status, data = cls.call(client, "/api/account/register", {
                "username": "diffusion_" + name, "display_name": name, "password": "example-password-123",
            })
            if status != 201:
                raise RuntimeError(data)
            cls.clients[name] = (client, data["csrf"])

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

    def test_routes_require_a_session_and_csrf_token(self):
        anonymous = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        for path in ("/api/diffusion/hide", "/api/layered/hide", "/api/diffusion/reveal", "/api/diffusion/detect",
                     "/api/diffusion-lsb/hide", "/api/diffusion-lsb/reveal",
                     "/api/diffusion-hd/hide", "/api/diffusion-hd/reveal", "/api/diffusion-hd/detect"):
            with self.subTest(path=path):
                self.assertEqual(self.call(anonymous, path, {})[0], 401)
                client, _ = self.clients["sender"]
                self.assertEqual(self.call(client, path, {})[0], 403)

    def test_invalid_requests_fail_before_using_the_model(self):
        status, data = self.as_role("sender", "/api/diffusion/hide", {"message": "x" * 24})
        self.assertEqual(status, 422)
        self.assertIn("23", data["error"])
        self.assertEqual(self.as_role("sender", "/api/diffusion/hide", {"message": ""})[0], 422)
        self.assertEqual(self.as_role("sender", "/api/diffusion/hide", {"message": "x", "seed": 1})[0], 422)
        self.assertEqual(self.as_role("receiver", "/api/diffusion/reveal", {"image": "", "key": "zz"})[0], 422)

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

    def test_hd_hide_reveal_and_detect_with_subject_in_the_key(self):
        from test_diffusion_noise_stego import analytic_model
        from diffusion_channel import hd_stego

        message = "HD mode: a photo-sized secret — " + "x" * 150
        self.assertEqual(self.as_role("sender", "/api/diffusion-hd/hide", {"message": "x" * 223})[0], 422)
        self.assertEqual(self.as_role("sender", "/api/diffusion-hd/hide", {"message": "hi", "subject": "cat"})[0], 422)
        with patch.object(hd_stego, "_pretrained_model", return_value=analytic_model()):
            status, hidden = self.as_role("sender", "/api/diffusion-hd/hide", {"message": message, "subject": "face"})
            self.assertEqual(status, 200, hidden)
            self.assertRegex(hidden["key"], r"^hd-face:[0-9a-f]{64}$")
            self.assertEqual(hidden["metadata"]["output_size"], [256, 256])
            status, revealed = self.as_role("receiver", "/api/diffusion-hd/reveal", {"image": hidden["image"], "key": hidden["key"]})
            self.assertEqual((status, revealed), (200, {"message": message, "method": "diffusion-hd", "subject": "face"}))
            wrong_subject = hidden["key"].replace("hd-face:", "hd-church:")
            status, failed = self.as_role("receiver", "/api/diffusion-hd/reveal", {"image": hidden["image"], "key": wrong_subject})
            self.assertEqual(status, 422)
            self.assertIn("No message for this key", failed["error"])
            self.assertEqual(self.as_role("receiver", "/api/diffusion-hd/reveal", {"image": hidden["image"], "key": "ab" * 32})[0], 422)
            status, report = self.as_role("receiver", "/api/diffusion-hd/detect", {"image": hidden["image"], "key": hidden["key"]})
            self.assertEqual(status, 200)
            self.assertTrue(report["keyed"]["message_found"])
            status, report = self.as_role("receiver", "/api/diffusion-hd/detect", {"image": hidden["image"], "subject": "face"})
            self.assertIsNone(report["keyed"])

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

    def test_diffusion_lsb_round_trip_with_a_rectangular_carrier(self):
        import base64
        import io
        import numpy as np
        from PIL import Image
        from test_diffusion_noise_stego import analytic_model
        from diffusion_channel import noise_stego

        cover = np.full((100, 120, 3), 128, dtype=np.uint8)
        encoded = base64.b64encode(noise_stego.encode_png(cover)).decode("ascii")
        with patch.object(noise_stego, "_pretrained_model", return_value=analytic_model()):
            status, hidden = self.as_role("sender", "/api/diffusion-lsb/hide", {"image": encoded, "message": "meet at noon"})
            self.assertEqual(status, 200, hidden)
            self.assertEqual(hidden["metadata"]["method"], "diffusion-noise+lsb")
            with Image.open(io.BytesIO(base64.b64decode(hidden["image"]))) as output:
                self.assertEqual(output.size, (120, 100))
                np.testing.assert_array_equal(np.asarray(output) & 254, cover & 254)
            status, revealed = self.as_role("receiver", "/api/diffusion-lsb/reveal", {"image": hidden["image"], "key": hidden["key"]})
            self.assertEqual((status, revealed), (200, {"message": "meet at noon", "method": "diffusion+lsb"}))
            self.assertEqual(self.as_role("receiver", "/api/diffusion-lsb/reveal", {"image": hidden["image"], "key": "ab" * 32})[0], 422)

    def test_diffusion_lsb_bad_requests_do_not_load_a_model(self):
        import base64
        import numpy as np
        from diffusion_channel import noise_stego

        def png(size):
            return base64.b64encode(noise_stego.encode_png(np.zeros((size, size, 3), np.uint8))).decode("ascii")

        with patch.object(noise_stego, "_pretrained_model") as model:
            for body in ({"image": png(100), "message": ""},
                         {"image": png(100), "message": "x" * 24},
                         {"image": png(10), "message": "hi"},
                         {"image": "bad PNG", "message": "hi"},
                         {"image": png(100), "message": "hi", "seed": 1}):
                with self.subTest(body=list(body)):
                    self.assertEqual(self.as_role("sender", "/api/diffusion-lsb/hide", body)[0], 422)
            self.assertEqual(self.as_role("receiver", "/api/diffusion-lsb/reveal", {"image": png(100), "key": "ab" * 32})[0], 422)
            model.assert_not_called()
