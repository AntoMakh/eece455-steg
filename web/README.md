# Lackrypt

From the repository root, with Python 3.10 or later:

```sh
python -m pip install -e .
python web/server.py
```

On Windows, you can also run `powershell -NoProfile -ExecutionPolicy Bypass
-File .\Start-Lackrypt.ps1` from the repository root. It uses the project's
`.venv` when present, or accepts `-Python C:\path\to\python.exe`. Keep the
server terminal open while using the site. The launcher checks whether
Lackrypt is already running before attempting another start.

Open `http://127.0.0.1:8000/`.
The website opens a separate **login page** at `/login`. Create an account or
sign in to the workspace at `/app`. Choose **Sender** to generate a carrier
and hide a message, or **Receiver** to recover one. Both tools, analysis, and
**Messages** are available from the same account.
**Hide sidebar** and **Show sidebar** save your preference in this browser.

## Accounts and conversations

Choose **Create account**, enter a display name, username, and a password of
at least 10 characters. Usernames are case insensitive and use 3–24 letters,
numbers, or underscores. These are project accounts, separate from GitHub.

In **Messages**, search for a teammate by username. Select their name and send
a message or attach a file. Messages refresh about every three seconds
while the page is visible. Conversations and files are accessible only to the
two participants. Scroll back with **Load earlier messages** for long threads.

After hiding a message on **Sender**, select **Send in chat**. Choose your
recipient and send the attached stego file. The recovery key is not attached
automatically: share it separately. The recipient can choose **Open in Receiver**
on a PNG or TXT attachment, paste the key, and recover the secret. Chat preserves
the original file bytes. Other image types can be downloaded normally.

To test two accounts on one computer, use a normal browser window for the
sender and a private/incognito window or another browser profile for the
receiver, both opening the same server URL. Two ordinary tabs share one login.

Accounts, messages, and attachments persist across restarts in the local
SQLite database. Chat text itself is not end-to-end encrypted. This server
binds to localhost; people on different computers need a separately hosted
shared service before they can chat with one another. See
[account design and local setup](../docs/accounts_chat.md).

## Choose or generate a carrier

The sender accepts PNG, JPEG, and WebP images up to 24 MB and 4 megapixels,
with at most 4096 pixels per side. It converts the image to an opaque PNG,
filling transparent areas with white. Always send the exported stego PNG.

For Lea's diffusion baseline, install the optional dependencies with
`python -m pip install -e ".[diffusion]"`, restart the server, and select
**Generate image**. The CPU model generates at 32 pixels and exports at
512 pixels before embedding. See [diffusion setup](../docs/diffusion_channel.md)
for the pinned model, first-run download, runtime, and limitations.

## Hide a message in the diffusion noise

On the **Sender** page, choose **Diffusion noise · message becomes the image** and
enter up to 23 UTF-8 bytes. No carrier is needed: the server encrypts the
message into the diffusion model's starting noise and denoises it into a new
32 × 32 picture, zoomed to 512 × 512 as pixel art. Each image is revealed once
on the server before export, so a returned PNG is known to decode. Expect about
10 seconds per image on CPU, plus the model load on the first request.

The **Receiver** page uses the same 64-character key format as Fourier. For a
square 512-pixel PNG it tries the diffusion decoder first, then Fourier. The
**Image analysis** page has a separate **Diffusion noise check** that runs the
model backwards on a PNG, with or without a key. See
[noise-channel steganography](../docs/diffusion_channel.md#noise-channel-steganography).

## Hide and recover in a PNG

On the **Sender** page, choose **Fourier · frequency domain**, pick an opaque PNG
or use the built-in sample, then enter a short UTF-8 message. A 512 × 512
carrier holds up to 129 message bytes. Fourier mode supports still PNGs up to
4,194,304 pixels and up to 4096 pixels per side.

Download the original stego PNG and share its 64-character hexadecimal key
separately. On the **Receiver** page, upload that file and paste the key. Lackrypt
recognizes the key format and runs the corresponding extractor. The
Fourier PNG and key also work with Charbel's standalone image steganography
demo. The sender view shows the cover/stego slider, FFT spectra, amplified
pixel differences and the embedding block map.

The **LSB baseline** keeps its original PNG and key format and works in the
standalone HTML. Fourier, text file embedding, and text analysis run on the
local Python server.

## Hide and recover in a text file

On the **Sender** page, choose **Text file · zero-width encoding**. Paste ordinary
cover text or use the sample, enter a secret message, and click **Hide in text**.
The text encoder embeds Charbel's AES-GCM packet using zero-width characters.
It supports up to 222 message bytes in a UTF-8 file of up to 128 KiB.

Download the original `steg-relay.txt` and share the 64-character hexadecimal
key separately. On the **Receiver** page, upload the original text file and paste
that key. Keep the original file because editing it may remove the zero-width
characters. **Text analysis** is a separate check for evidence of hiding.

## Text analysis

Select **Text analysis**. Paste text, upload the
original UTF-8 file, or use **Try a sample**. Uploading the original file preserves
its bytes, including its byte order mark, invisible characters and line endings.
The server accepts up to 128 KiB per check and runs on the local machine.
Run a **Full scan** or check for invisible characters, whitespace and line
endings, look-alike letters, or English word choice.

The page reports the character and linguistic decisions, scores and thresholds
separately. It shows evidence and any available line, column and context. The
linguistic detector is advisory and may be inapplicable, for example for a short
sample. The server uses the repository's existing text-analysis configuration and
its checked-in linguistic model. See [text analysis](../docs/text_analysis.md)
for the detector design, limitations and evaluation.

## Image analysis

To try the LSB lab, go to **Sender**, choose **Use sample image** and **LSB baseline**,
enter a short message, and select **Hide in PNG**. Choose **Analyze cover and stego**
on the result. **Image analysis** opens the two PNGs side by side and compares
their intensity-pair statistics. It also reports each image's known-format
checks and advisory learned score. Each scan uses one PNG independently, and
the cover and stego labels come from the demo. Select **Retry pair analysis**
if either scan fails.

For a blind check, select **Image analysis** and upload an original PNG, JPEG,
or WebP under **Single image inspection**. The page
reports recognized packet framing, statistical measurements, and an
experimental learned score separately. Analysis uses the original pixels.
The learned model is advisory and has a limited resized-image benchmark.
See [image analysis](../docs/image_analysis.md) for methods, held-out results,
and applicability. Use **Receiver** with the recovery key to decrypt a message.

