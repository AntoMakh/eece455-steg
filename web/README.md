# Steg Relay

From the repository root, with Python 3.10 or later:

```sh
python -m pip install -e .
python web/server.py
```

Open `http://127.0.0.1:8000/` and select **Analyze text**. Paste text, upload the
original UTF-8 file, or use **Try a sample**. Uploading the original file preserves
its bytes, including its byte order mark, invisible characters and line endings.
The server accepts up to 128 KiB per check and runs on the local machine.

The page reports the character and linguistic decisions, scores and thresholds
separately. It shows evidence and any available line, column and context. The
linguistic detector is advisory and may be inapplicable, for example for a short
sample. The server uses the repository's existing text-analysis configuration and
its checked-in linguistic model. See [text analysis](../docs/text_analysis.md)
for the detector design, limitations and evaluation.

**Hide message** and **Recover message** work in the standalone HTML as well.
**Analyze text** requires the Python server.
