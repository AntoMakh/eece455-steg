# Accounts and private conversations

Lackrypt provides real project accounts and a two-person messenger on the
existing Python server. This is person-to-person chat, not an AI chatbot.
It adds no external service, API key, or runtime dependency.

## Local use

Install the project and start `python web/server.py`, then open
`http://127.0.0.1:8000/`. Create one account per participant. Choose Sender or
Receiver when signing in. `/login` contains the account form; `/app` requires
a signed-in session and contains the actual website. A Sender can generate,
encrypt, and hide messages, then chat with a receiver. A Receiver can open the
inbox and recover the received message. Both roles can use analysis and chat.
The server rejects hiding/generation requests from Receiver sessions and
recovery requests from Sender sessions. **Change role** signs out and returns
to login. Users may choose either role on their next sign-in; these are
workflow roles, not administrator-assigned permissions. Each session keeps
its own selected role even if the same account signs in elsewhere.

Use separate browser profiles or a normal and a private window to test two
accounts. Ordinary tabs in one profile share the session cookie. Both clients
must use the same server and hostname. Find a recipient by username under
Messages, then send text or an attachment. Both directions appear in the same
conversation, with original file downloads and cursor-based history.

The local server listens on `127.0.0.1` only. It does not yet connect teammates
on separate computers. Internet deployment requires an HTTPS application
server, shared persistent storage, secure cookies, and deployment-specific
origin configuration; merely sharing a localhost link will not work.

## Steganography workflow

1. In Sender, encrypt and embed the secret using the existing pipeline.
2. Select **Send in chat** to stage the exported file without sending the key.
3. Select a recipient and send. A caption is optional.
4. The recipient selects **Open in Receiver** on a PNG or TXT attachment.
5. Paste the separately shared recovery key and recover the authenticated secret.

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
and scoped to the application. It is deliberately not Secure on HTTP localhost;
a hosted version must use HTTPS and Secure cookies. CSRF tokens are checked
on authenticated POST requests, including all existing analysis and recovery
APIs. Login and signup require a custom request header. Host and Origin checks
reject cross-site requests. Login/signup and message sending have rate limits.

Messages and file reads are scoped to their two participants using the current
session identity; callers cannot choose the sender identity. Usernames are
searchable by prefix only after login. The user interface renders names and
messages as text, rather than HTML. Sessions and conversations survive server
restarts. There is no email verification, password reset, account deletion,
group chat, read receipt, or AI reply service in this local version.

Back up the database with SQLite's backup interface, or stop the server before
copying the database and any accompanying WAL files. The server operator can
read chat text and attachment bytes; participant access checks do not encrypt
the database against its owner.

## Routes

| Route | Access | Purpose |
| --- | --- | --- |
| `GET /api/account/me` | Public | Current account and session CSRF token, or signed-out state |
| `POST /api/account/register` | Public with client header | Create account and session |
| `POST /api/account/login` | Public with client header | Sign in and choose starting view |
| `POST /api/account/logout` | Session + CSRF | Revoke current session |
| `GET /login` | Public | Separate login and signup page |
| `GET /app` | Session | Protected role-specific website |
| `GET /api/chat/people?q=...` | Session | Search username prefix, up to 20 results |
| `GET /api/chat/conversations` | Session | Most recent 50 conversations |
| `GET /api/chat/messages?with=ID` | Session | Latest 100 messages with that participant |
| `GET /api/chat/messages?with=ID&after=N` | Session | Next 100 messages after a cursor |
| `GET /api/chat/messages?with=ID&before=N` | Session | Previous 100 messages before a cursor |
| `POST /api/chat/send` | Session + CSRF | Send text and/or one original attachment |
| `GET /api/chat/files/ID` | Participant session | Download original attachment |

The browser polls about every three seconds while Messages is visible.
The polling cursor tracks fetched messages independently of sent messages so
a simultaneous reply is not skipped when the current user sends a message.

## Verification

```sh
python -m unittest discover -s tests -p test_accounts.py -v
```

Tests use temporary databases and an actual local HTTP server. They cover
password/session handling, expiration, rate limiting, signup validation,
case-insensitive login, view preferences, history paging, participant isolation,
origin and CSRF rejection, malformed attachments, cookie flags, and encrypted
PNG delivery followed by successful recovery in the other account. They do
not create demonstration users in the application's real account database.
