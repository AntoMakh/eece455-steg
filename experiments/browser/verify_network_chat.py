"""Verify HTTPS LAN chat and LSB recovery in two isolated browser processes.

Uses temporary accounts and storage. No existing account data is changed.
"""

import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def verify(executable):
    with tempfile.TemporaryDirectory(prefix="lackrypt-lan-check-") as directory:
        temporary = Path(directory)
        log_path = temporary / "server.log"
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "web/server.py"), "--lan", "--port", "0"],
                cwd=ROOT, env={**os.environ, "LACKRYPT_DATA_DIR": str(temporary / "data")},
                stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 30
                url = None
                while time.monotonic() < deadline:
                    contents = log_path.read_text(encoding="utf-8")
                    urls = re.findall(r"available at (https://[^/]+)/", contents)
                    url = next((value for value in urls if not value.startswith(("https://127.", "https://localhost"))), None)
                    if url:
                        break
                    if process.poll() is not None:
                        raise RuntimeError(contents)
                    time.sleep(0.1)
                if not url:
                    raise RuntimeError("The LAN server did not publish a network address.")
                result = verify_browsers(url, executable, temporary)
            finally:
                process.terminate()
                process.wait(timeout=15)
    return result


def verify_browsers(url, executable, temporary):
    with sync_playwright() as playwright:
        # Separate processes exercise two independently active browser windows.
        first = playwright.chromium.launch(executable_path=executable)
        second = playwright.chromium.launch(executable_path=executable)
        try:
            contexts = [browser.new_context(ignore_https_errors=True, service_workers="block")
                        for browser in (first, second)]
            pages, users = [], []
            for context, username, display in zip(contexts, ("lan_alice", "lan_bob"), ("LAN Alice", "LAN Bob")):
                response = context.request.post(url + "/api/account/register", data={
                    "username": username, "display_name": display, "password": "network-test-password-455",
                }, headers={"X-Lackrypt-Client": "web", "Origin": url})
                assert response.status == 201, response.text()
                session = response.json()
                users.append(session["user"])
                progress = context.request.post(url + "/api/account/progress", data={"course_passed": True},
                                                headers={"X-CSRF-Token": session["csrf"], "Origin": url})
                assert progress.ok, progress.text()
                page = context.new_page()
                page.goto(url + "/app#chats")
                page.wait_for_function("document.body.dataset.auth === 'ready'")
                assert page.evaluate("isSecureContext && Boolean(crypto.subtle)")
                pages.append(page)
            alice, bob = pages
            alice.locator(".chat-person").filter(has_text="LAN Bob").click()
            bob.locator(".chat-person").filter(has_text="LAN Alice").click()
            for page in pages:
                page.wait_for_function("!document.getElementById('chat-compose-fields').disabled")

            alice.locator("#chat-text").fill("Live message from Alice")
            alice.locator("#chat-send").click()
            bob.locator(".chat-bubble").filter(has_text="Live message from Alice").wait_for()
            bob.locator("#chat-text").fill("Live reply from Bob")
            bob.locator("#chat-send").click()
            alice.locator(".chat-bubble").filter(has_text="Live reply from Bob").wait_for()

            polls = []

            def stall_first_poll(route):
                polls.append(route)
                if len(polls) > 1:
                    route.continue_()

            bob.route("**/api/chat/messages?*after=*", stall_first_poll)
            deadline = time.monotonic() + 10
            while not polls and time.monotonic() < deadline:
                bob.wait_for_timeout(100)
            assert polls, "The receiver never polled for new messages."
            alice.locator("#chat-text").fill("Message during a stalled poll")
            alice.locator("#chat-send").click()
            bob.locator(".chat-bubble").filter(has_text="Message during a stalled poll").wait_for(timeout=25000)
            assert len(polls) >= 2, "Chat did not recover after the stuck request."

            contexts[1].set_offline(True)
            alice.locator("#chat-text").fill("Catch up after reconnecting")
            alice.locator("#chat-send").click()
            contexts[1].set_offline(False)
            bob.locator(".chat-bubble").filter(has_text="Catch up after reconnecting").wait_for(timeout=15000)

            secret = "LAN secret 455"
            encoded = alice.evaluate("""async message => {
                const canvas = sampleImage();
                const pixels = pixelsOf(canvas);
                const key = await RelayCodec.hide(pixels.data, message);
                canvas.getContext('2d').putImageData(pixels, 0, 0);
                return {key, image: await encodePng(await pngBlob(canvas))};
            }""", secret)
            carrier = temporary / "network-stego.png"
            carrier.write_bytes(base64.b64decode(encoded["image"]))
            alice.locator("#chat-file").set_input_files(str(carrier))
            alice.locator("#chat-text").fill("The original carrier")
            alice.locator("#chat-send").click()
            bob.locator(".chat-bubble").filter(has_text="The original carrier").wait_for(timeout=15000)
            thread = contexts[1].request.get(url + "/api/chat/messages?with=" + users[0]["id"]).json()
            attachment = next(row["attachment"] for row in thread["messages"] if row.get("attachment"))
            downloaded = contexts[1].request.get(url + attachment["url"])
            assert downloaded.ok and downloaded.body() == carrier.read_bytes()
            received = temporary / "received.png"
            received.write_bytes(downloaded.body())
            bob.evaluate("location.hash = '#studio/reveal'")
            bob.locator("#received-file").set_input_files(str(received))
            bob.locator("#provided-key").fill(encoded["key"])
            bob.wait_for_function("recover.canvas !== null")
            bob.locator("#recover-form").evaluate("form => form.requestSubmit()")
            bob.wait_for_function("document.getElementById('recovered').textContent === 'LAN secret 455'")
            return {"url": url, "https_browser_crypto": True, "bidirectional_live_chat": True,
                    "stalled_poll_recovered": True, "reconnect_caught_up": True,
                    "original_attachment_preserved": True,
                    "lsb_message_recovered": True,
                    "scope": "Two browser processes on one computer through its LAN address"}
        finally:
            first.close()
            second.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-executable", required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.browser_executable), indent=2))
