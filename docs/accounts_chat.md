# Accounts and private conversations

Lackrypt provides real project accounts and a two-person messenger on the
existing Python server. This is person-to-person chat, not an AI chatbot.
It adds no external service, API key, or runtime dependency.

## Local use

Install the project and start `python web/server.py`, then open
`http://127.0.0.1:8000/`. Create one account per participant. `/login` contains
the account form and `/app` is the signed-in workspace. Every account can use
**Sender** to generate a carrier and hide a message, **Receiver** to recover
a message, and the analysis and chat tools.

Use separate browser profiles or a normal and a private window to test two
accounts. Ordinary tabs in one profile share the session cookie. Both clients
must use the same server and hostname. Find a recipient by username under
Messages, then send text or an attachment. Both directions appear in the same
conversation, with original file downloads and cursor-based history.

The default server listens on `127.0.0.1`. Run `python web/server.py --lan`
for HTTPS on the same network, or configure an exact HTTPS tunnel address
with `--public-url`. Network sessions use the same persistent SQLite store,
participant checks, and CSRF checks. See the [network demo guide](network_demo.md)
for device certificate setup, firewall instructions, and the two-device test.

## Steganography workflow

1. In **Studio · Hide** (or with **Hide a secret** in a chat), encrypt and embed the secret.
2. Select **Send in chat** to stage the exported file. The key is not attached.
3. Choose a person under **People** and send the file.
4. Select **Insert key** and send the recovery key as its own message. The
   recipient sees it as a key card with **Copy key**. This manual step is
   deliberate: it shows why a covert channel keeps the file and key apart.
5. The recipient selects **Reveal** on the image, pastes the key in
   **Studio · Reveal**, and recovers the authenticated secret. The page names
   the method that decrypted it.

Attachments are stored and returned as their original bytes; the chat does not
resize, recompress, or strip metadata. PNG, JPEG, and WebP images are limited
to 12 MiB, 4 megapixels, and 4096 pixels per side. UTF-8 TXT attachments are
limited to 128 KiB. Only PNG and TXT attachments have the recovery shortcut;
the existing receiver needs an original supported carrier.

Chat captions are ordinary server-stored text, not end-to-end encrypted.
Participants should use Sender for secret content. Files and keys are not
automatically paired in the database. Anyone holding the recovery key and
original stego file can recover its secret.

## Persistence and access

`src/relay_accounts/` owns the SQLite account and conversation store. The
database defaults to `data/local/lackrypt.sqlite3`. Set `LACKRYPT_DATA_DIR`
before starting the server to use another persistent directory. Keep this
directory private to the operator; account data and attachments are not part
of Git. Sign-out removes that session from the server and reloads the page,
discarding the previous account's in-memory files and keys.

Passwords use per-account random salts and PBKDF2-HMAC-SHA256 with 600,000
iterations. Sessions use random tokens, stored only as hashes in the database,
and expire after seven days. The localhost cookie is HttpOnly, SameSite=Strict,
and scoped to the application. HTTPS connections and configured HTTPS tunnel
origins receive Secure cookies. CSRF tokens are checked
on authenticated POST requests, including all existing analysis and recovery
APIs. Login and signup require a custom request header. Host and Origin checks
reject cross-site requests. Login/signup and message sending have rate limits.

Messages and file reads are scoped to their two participants using the current
session identity; callers cannot choose the sender identity. Usernames are
searchable by prefix only after login. The user interface renders names and
messages as text, rather than HTML. Sessions and conversations survive server
restarts. People see who is online (active in the last 30 seconds), a typing
indicator, unread counts, and a "seen" mark once the other person has read
their latest message. There is no email verification, password reset, account
deletion, group chat, or AI reply service in this local version.

Back up the database with SQLite's backup interface, or stop the server before
copying the database and any accompanying WAL files. The server operator can
read chat text and attachment bytes; participant access checks do not encrypt
the database against its owner.

## Routes

| Route | Access | Purpose |
| --- | --- | --- |
| `GET /api/account/me` | Public | Current account and session CSRF token, or signed-out state |
| `POST /api/account/register` | Public with client header | Create account and session |
| `POST /api/account/login` | Public with client header | Sign in to the workspace |
| `POST /api/account/logout` | Session + CSRF | Revoke current session |
| `GET /login` | Public | Separate login and signup page |
| `GET /app` | Session | Workspace with sending, recovery, analysis, and chat |
| `GET /api/chat/people?q=...` | Session | Search username prefix, up to 20 results |
| `GET /api/chat/conversations` | Session | Most recent 50 conversations |
| `GET /api/chat/messages?with=ID` | Session | Latest 100 messages with that participant |
| `GET /api/chat/messages?with=ID&after=N` | Session | Next 100 messages after a cursor |
| `GET /api/chat/messages?with=ID&before=N` | Session | Previous 100 messages before a cursor |
| `POST /api/chat/send` | Session + CSRF | Send text and/or one original attachment |
| `GET /api/chat/files/ID` | Participant session | Download original attachment |
| `GET /api/chat/directory` | Session | Everyone else, online first, with unread counts |
| `GET /api/chat/status?with=ID` | Session | That person's presence, typing state, and read position |
| `POST /api/chat/typing` | Session + CSRF | `{recipient_id, active}`; lasts five seconds unless renewed |
| `POST /api/chat/read` | Session + CSRF | `{peer_id, last_id}`; read positions only move forward |
| `GET /api/chat/gallery` | Session | Image attachments this user sent or received |
| `GET /api/account/progress` | Session | Course lessons, quiz result, and tour state |
| `POST /api/account/progress` | Session + CSRF | Merge `lessons`, `course_passed`, `quiz_score`, `tour_done` |

While Chats is open, the browser checks for new messages about every 1.8
seconds and the other person's status every 1.5 seconds; the people list
refreshes every 5 seconds on any page. Presence writes are throttled to one
every 10 seconds per user.
The polling cursor tracks fetched messages independently of sent messages so
a simultaneous reply is not skipped when the current user sends a message.

## Verification

```sh
python -m unittest discover -s tests -p test_accounts.py -v
```

Tests use temporary databases and an actual local HTTP server. They cover
password/session handling, expiration, rate limiting, signup validation,
case-insensitive login, access to both tools in one session, history paging, participant isolation,
origin and CSRF rejection, malformed attachments, cookie flags, and encrypted
PNG delivery followed by successful recovery in the other account. They do
not create demonstration users in the application's real account database.
