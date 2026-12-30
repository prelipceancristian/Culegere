# Step 17: Login — gate the web app and the bank behind authentication

Status: Spec written

## Goal

Require a login with at least one admin account before any bank content is
reachable in the browser — every browse, exercise, image and sheet route
(including `/sheets/mcp/{id}` and `/images/{path}`) is denied to a request
without an authenticated session — while the built-in web chat and the six MCP
tools keep working and MCP connector auth (#45) stays a separate, unchanged
front.

## Context

- Backlog card: "Login: gate the web app and bank behind authentication". It is
  foundational, the login half of the hosted phase, and must land (together with
  #45) before #65 (Cloudflare Tunnel) exposes anything public.
- Today `src/culegere/webapp.py` has **no authentication at all**. `create_app`
  (`webapp.py:78`) registers, all returning bank content immediately:
  `/` and `/chat` (`chat_home`/`chat_send`, the built-in chat), `/chat/reset`,
  `/sheets/chat/{sheet_id}`(+`/barem`), `/sheets/mcp/{sheet_id}`(+`/barem`),
  `/sources`, `/sources/{source_id}`, `/sources/{source_id}/exercises/{exercise_id}`,
  `/sheets/en`, `/sheets/personalised`, `/sheets/personalised/sheet`, and the
  image server `/images/{path}` (`image_file`, `webapp.py:477`). The only
  "session" today is the per-browser chat session (`SESSION_COOKIE =
  "culegere_chat"`, `webapp.py:46`), an in-memory token created for the AI chat,
  not an authentication.
- The read path deliberately uses a non-admin actor: `VIEWER = Actor("teacher")`
  (`webapp.py:43`) and `chat.READER` (`chat.py:26`). Core reads are allowed to a
  teacher; core writes require `ADMIN`. Login gates *access to the routes*, not
  the read actor, so the web app keeps reading through the core layer exactly as
  it does now.
- Decisions so far deferred a user table and login (`specs/decisions.md`
  "Users scope", 2026-12-23): "No user table, password handling or login yet".
  This step reverses that deferral for a single admin only; multi-user is still
  out.
- The sibling card #45 (`specs/step-16.md`) gates the MCP **Streamable HTTP**
  endpoint with a shared API key (Part A, settled) and kept an open Part B
  proposing short-lived **signed URLs** for the routes this step gates. That
  Part B is **dropped project-wide**: this step gates all of them by login, so
  the "open from any browser" idea is retired. #45 therefore reduces to its Part
  A key gate (its own spec must be updated to drop Part B when it is built).
- `chat._webapp_reachable(base_url)` (`chat.py:70`) probes `GET {base_url}/` and
  treats only a 2xx as "running"; the MCP `save_sheet`/`export_sheet`/
  `export_answer_key` call it before writing/returning a URL. Because
  `urllib.request.urlopen` follows redirects, an unauthenticated `/` that
  **redirects** to a public `/login` (which renders `200`) keeps this probe
  working with **no change to `chat.py`**. If instead `/` returned `401`/`403`,
  the MCP tools' reachability check would break. This constrains the choice in
  "Unauthenticated behaviour" below.
- Password handling must follow the key-storage pattern already used elsewhere:
  resolve secrets from an env var first, then `secrets/`; `secrets/` is
  gitignored and never committed (`ai.get_chat_api_key`, `ai.py:86`). There is no
  password-hashing dependency in `pyproject.toml`, so hashing uses the standard
  library.

## Scope

Included:

- A login page and session cookie, with the web app gated so every bank and chat
  route requires an authenticated session.
- At least one admin account, created by an explicit bootstrap command, with the
  password **hashed** (never stored or logged in the clear) and compared in
  constant time.
- Denial of missing/invalid/expired/forged sessions on every protected route, so
  there are no publicly enumerable bank images or transcriptions.
- A logout that clears the session.
- Tests (`tests/test_step17.py`) and README/roadmap/decisions updates.

Explicitly out of scope / deferred:

- **Multi-user:** roles beyond the single admin (invited teachers), role-based
  permissions, per-teacher usage limits, the invitation flow.
- **Password reset**, change-password, or account recovery; there is exactly one
  admin account for now.
- **MCP connector auth (#45):** the shared API-key gate on the MCP Streamable
  HTTP transport is not implemented here and `mcp.py` is not changed by this
  step. #45's signed-URL idea is dropped everywhere (see the top-call decision
  below).
- **#65 (Cloudflare Tunnel)** and any public hosting; nothing is exposed until
  both this step and #45 are in.
- Any change to the six MCP tools' names/schemas/handlers, `chat.py`
  conversation flow, the `culegere.ai` import ban in `mcp.py`, or the
  `/sheets/chat/{id}` in-memory backend.

## Design

### 1. Password hashing (standard library, no new dependency)

- Use `hashlib.pbkdf2_hmac("sha256", password, salt, iterations)` with a random
  per-user salt from `secrets.token_bytes(16)` and a fixed iteration count large
  enough to be deliberate (e.g. 600 000, tuned once at implementation to stay
  fast enough on the target Windows machine). Format the stored value as a single
  string `pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>` so the parameters are
  self-describing and can be upgraded later without a schema change.
- Verify with `pbkdf2_hmac` recomputation compared via `hmac.compare_digest`
  (never `==`), and take the same time path for a missing user (hash against a
  dummy salt) so username probing is not trivially timing-different.
- A `hash_password(password) -> str` / `verify_password(password, stored) -> bool`
  pair lives next to the user operations (see below) and is unit-tested without a
  database. Passwords are never `print`ed or included in logs.

### 2. Single admin account and storage

Recommended default (confirm in Open questions): a proper `users` table in the
bank database, so the deferred multi-user work has a home and database access
stays in one layer.

- `db.py`: bump `SCHEMA_VERSION` to 5 and add `_migrate_v4_to_v5()` (additive
  only — a `CREATE TABLE`, no rewrite, no existing rows touched):

  ```
  CREATE TABLE users (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      username TEXT NOT NULL UNIQUE,
      password_hash TEXT NOT NULL,
      role TEXT NOT NULL DEFAULT 'admin' CHECK (role IN ('admin', 'teacher')),
      created_at TEXT NOT NULL
  );
  ```

  plus `create_user(username, password_hash, role, created_at)` and
  `get_user(username) -> dict | None` (selected to a dict, `None` when absent).
- `core.py`: `create_admin(username, password, bank_dir)` (validates a non-empty
  username/password, hashes, then `db.create_user(role="admin")`) and
  `verify_admin(username, password, bank_dir) -> bool` (looks up the user,
  `verify_password`, returns whether the *stored admin* authenticated). The
  username is treated case-sensitively. `verify_admin` is not a bank write, so it
  does not take an `Actor`; it is the login path itself.
- Bootstrap UX mirrors step-16's fail-closed style. Add a `--create-admin` action
  to `webapp.main()` (or reuse `cli.py`):
  - username: `--admin-user` default `admin`; password: `CULEGERE_ADMIN_PASSWORD`
    env var, or interactive `getpass.getpass` (standard library, works on
    Windows/macOS/Linux) when absent. The password is never echoed and never
    written anywhere in the clear.
  - `create_admin` writes only the hash. Creating an admin for an existing
    username is an error (no silent overwrite of the password).
- `main()`: after parsing args, if no admin exists in the bank, **fail closed**
  — print a Romanian message telling the operator to run `--create-admin` and
  exit non-zero, binding no port. This prevents ever serving the bank un-gated
  because nobody set up an account.

### 3. Session mechanism

Recommended default (confirm in Open questions): a **stateless signed cookie**,
reusing the `hmac`/`secrets` idiom of `specs/step-16.md` rather than adding a
server-side store.

- Session secret resolved like other secrets: `CULEGERE_SESSION_SECRET` env var
  first, else `secrets/session_secret.txt`; if neither exists, generate one with
  `secrets.token_urlsafe(32)` at startup (sessions therefore invalidate on
  restart, which matches the chat's in-memory behaviour and is acceptable for a
  single local admin). `secrets/` stays gitignored.
- On successful login, sign a token carrying an expiry timestamp (e.g. a
  session lifetime of 7 days) as `HMAC-SHA256(secret, payload)`; the cookie value
  is `payload.signature`. Verification recomputes the HMAC with
  `hmac.compare_digest` and checks the expiry.
- Cookie: `culegere_session`, `HttpOnly`, `SameSite=lax`, `path=/`. A separate,
  distinct name from the chat cookie `culegere_chat`, which continues to manage
  per-browser chat state and is unaffected.
- The login does not encode a username in the cookie beyond "is an authenticated
  admin" (single-user). If the future multi-user work needs a real identity, it
  will extend the signed payload then; this step's cookie carries `exp` only.

### 4. Which routes require login (the concrete surface)

Protected — every one of these requires a valid `culegere_session` cookie:

| Route | Today |
| --- | --- |
| `/` (chat home), `/chat`, `/chat/reset` | `chat_home`, `chat_send`, `chat_reset` |
| `/sheets/chat/{sheet_id}`, `/sheets/chat/{sheet_id}/barem` | `chat_sheet_page`, `chat_answer_key_page` |
| `/sheets/mcp/{sheet_id}`, `/sheets/mcp/{sheet_id}/barem` | `mcp_sheet_page`, `mcp_answer_key_page` |
| `/sources`, `/sources/{source_id}`, `/sources/{source_id}/exercises/{exercise_id}` | `sources_page`, `source_page`, `exercise_page` |
| `/sheets/en` | `en_sheet_page` |
| `/sheets/personalised`, `/sheets/personalised/sheet` | `personalised_page`, `personalised_sheet` |
| `/images/{path}` | `image_file` |

Public — reachable without a session:

| Route | Purpose |
| --- | --- |
| `/login` (GET + POST) | The login form and its submit; it must be reachable so anyone can authenticate, and it renders 200 so the MCP reachability probe keeps succeeding. |
| `/logout` (POST, or GET) | Clears the session cookie; harmless to keep behind login. |
| `/static/*` (mounted) | Local KaTeX + the app stylesheet; the login page uses inline styles so it renders even if `/static` were later tightened, but for now it stays public. |

### 5. Unauthenticated behaviour (keeps MCP reachability intact)

- For **HTML page routes**, an unauthenticated request returns
  `RedirectResponse("/login", status_code=303)`, **not** a 401/403. This is both
  good UX and, because `urllib.request` follows redirects, keeps
  `chat._webapp_reachable` returning `True` against the now-login-gated app with
  **zero changes to `chat.py`** (see Context).
- For the **image route** `/images/{path}`, an embedded `<img>` cannot follow a
  redirect usefully; return `404` when unauthenticated (do not reveal whether the
  file exists), as step-16 already prefers 404 over 401 for nonexistence
  concealment. A logged-in browser on a gated page always sends the cookie, so
  images render.
- `POST /login` with wrong credentials re-renders the login form (status 200)
  with a Romanian error and does **not** set the session cookie; with correct
  credentials it 303s to `/` and sets the cookie.

### 6. Login page, logout and interface language

- New template `templates/login.html`, Romanian with correct diacritics:
  heading "Autentificare", fields "Nume utilizator" / "Parolă", button
  "Conectează-te", error "Nume de utilizator sau parolă incorecte." The form
  `POST`s to `/login`.
- `base.html` header gains a "Deconectare" link to `/logout` (or a small
  `POST` form), shown only when a session exists.

### 7. Non-regression for the built-in chat and the MCP tools

- The six MCP tools (`search_exercises`, `select_exercises`, `save_sheet`,
  `export_sheet`, `export_answer_key`, `add_generated_exercises`) run in the MCP
  server process and never touch the web-app routes, so login does not change
  them. `mcp.py` still imports no `culegere.ai` and no bank-write function.
- `chat.py` is not changed: the built-in chat keeps its in-memory session backend
  and its separate `CULEGERE_CHAT_API_KEY`; it is now simply reached only after
  login. `_webapp_reachable`'s behaviour is preserved by making `/` redirect to a
  200 login page (Section 5).
- Existing web/chat **route-level** tests (`tests/test_webapp.py`,
  `tests/test_step5.py`, and the `/sheets/mcp/{id}` render assertion inside
  `tests/test_step7.py`) fetch routes without logging in, so those tests must be
  **updated** to authenticate (a shared `login(client, ...)` helper plus an admin
  seeded into the test bank via `core.create_admin`). Their content assertions —
  source names, exercise labels, sheet markup — stay the same; only the auth
  setup changes. There is no guarantee that they pass *unchanged*, and the spec
  should say so plainly.

## Acceptance criteria

1. **Quality gates.** `uv run pytest`, `uv run ruff check` and
   `uv run ruff format --check` are clean. Sample-dependent tests still skip when
   `samples/` is absent.

2. **Authentication required everywhere.** With a bank containing source(s),
   exercises, images and a saved MCP sheet, and an admin created, an
   **unauthenticated** `TestClient` (no cookie) is denied on every protected
   route: each of `/`, `/sources`, `/sources/1`, `/sources/1/exercises/1`,
   `/sheets/en`, `/sheets/personalised`, `/sheets/personalised/sheet`,
   `/sheets/chat/{id}`, `/sheets/mcp/{id}` and their `/barem` pages returns a 303
   to `/login` with no bank content in the body (no source filename, exercise
   label or transcription text). `GET /images/{known-path}` without a cookie
   returns 404 and never serves the bytes.

3. **Login succeeds and sets a session.** `POST /login` with the correct
   username/password returns 303 to `/` and sets an HttpOnly `culegere_session`
   cookie; a subsequent authenticated `GET /sources` returns 200 with the source
   list, and `GET /sources/1/exercises/1` returns 200 with the exercise and its
   image URL.

4. **Login fails safely.** `POST /login` with a wrong password (or unknown user)
   returns 200 (re-rendered form) containing the Romanian error and sets **no**
   session cookie; no redirect. A forged, tampered or expired `culegere_session`
   cookie is rejected (redirect to `/login`), not treated as a session.

5. **Password never stored in the clear.** The `users` table exposes no plaintext
   password: `get_user("admin")["password_hash"]` equals neither the password nor
   any base64/hex of it, and contains the `pbkdf2_sha256$<iter>$<salt>$<hash>`
   format. `verify_admin` returns `True` for the right password and `False` for
   the wrong one; two accounts created with the identical password receive
   different stored hashes (per-user salt). A code-level assertion (grep) confirms
   no column is named `password` and `verify_password` uses `hmac.compare_digest`.

6. **Admin bootstrap fails closed.** Starting the web app against a bank with no
   admin exits non-zero and prints a Romanian message, binding no port.
   `--create-admin` creates the admin (hash only, password via
   `CULEGERE_ADMIN_PASSWORD` or `getpass`) and a subsequent start serves
   normally. Re-running `--create-admin` for an existing username is an error.

7. **Logout.** `POST /logout` (or `GET /logout`) clears the cookie; an immediate
   `GET /sources` then 303s to `/login`.

8. **MCP tools and built-in chat keep working.** `tests/test_step7.py` (stdio,
   SSE and Streamable HTTP, per `specs/step-15.md`/`step-16.md`) passes, with the
   tool list still exactly the six names in order and `mcp.py` still free of a
   `culegere.ai` import. `chat._webapp_reachable("{base}")` still returns `True`
   against the login-gated app (assert on the redirect-to-200-login-path, or a
   live subprocess check). The built-in chat flow (after login) passes in
   `tests/test_step5.py` with the auth helper applied.

9. **No publicly enumerable bank images or transcriptions.** Unauthenticated
   requests to browse/detail/sheet routes return no transcription text and no
   image bytes; image requests without a session cannot be used to enumerate
   files by guessing paths.

## Open questions (confirm or change before implementation)

| Question | Proposed default |
| --- | --- |
| **(Decided — login everywhere, drop signed URLs.)** `/sheets/mcp/{id}`(+`/barem`), `/images/{path}` and the exercise links are treated exactly like every other bank route: login required, no signature and no "open from any browser" path. | All of these routes require a valid login session; there is no signed-URL mechanism. #45's Part B (short-lived signed URLs) is dropped project-wide, so #45 reduces to its Part A key gate. A plain browser without a session cannot open an MCP-returned sheet or image link. |
| **(Decided — `users` table.)** Where the admin and password live. | A `users` table in the bank DB (schema v5, additive migration), so the deferred multi-user work has a home and database access stays in one layer. |
| **(Decided — stateless signed cookie.)** Session mechanism. | A stateless signed cookie (`HMAC-SHA256` over `payload.signature` with an `exp`), secret from `CULEGERE_SESSION_SECRET` or `secrets/session_secret.txt`, generated on demand. Sessions invalidate on restart; acceptable for the single local admin. |
| **Session lifetime.** | 7 days, embedded in the signed cookie; no server-side revocation in this step. |
| **Password hashing parameters.** | `pbkdf2_hmac("sha256")`, per-user 16-byte salt, iterations ~600 000, stored as `pbkdf2_sha256$<iter>$<salt>$<hash>`. `hashlib.scrypt` is an acceptable alternative; both are standard library. Confirm the iteration count against the target Windows machine's speed. |
| **How the admin is bootstrapped.** | A `--create-admin` action reading `CULEGERE_ADMIN_PASSWORD` or `getpass`, default username `admin`; startup fails closed (Romanian message) when no admin exists. Alternative: first-run in-browser setup wizard (rejected as it opens a brief un-gated window). |
| **Unauthenticated status codes.** | Page routes 303 to `/login` (keeps `chat._webapp_reachable` working unchanged); `/images/{path}` 404 when unauthenticated. A blanket 401/403 would break the MCP reachability probe or require a `chat.py` change — decide if that trade-off is acceptable instead. |
| **`/static` gating.** | Keep `/static/*` public for simplicity; the login page uses inline styles so it does not depend on it. Tighten later if needed. |

## Dependencies

- Existing structure to build on: `webapp.create_app`/`main` and the route list
  above; `core.Actor`/`ROLES`/`ADMIN` and the read path (`VIEWER`/`READER`); `db.py`
  (`Database`, `_migrate*`, `SCHEMA_VERSION = 4`); and the secret-resolution
  idiom in `ai.get_chat_api_key` (`ai.py:86`).
- No new runtime dependency: `hashlib.pbkdf2_hmac`, `hmac`, `secrets` and
  `getpass` are standard library.
- Sibling #44/#45 (`specs/step-15.md`, `specs/step-16.md`): the Streamable HTTP
  transport and the shared API-key gate are a **separate front** and are not
  prerequisites. The access policy for `/sheets/mcp/{id}` and `/images/{path}` is
  settled here (login everywhere; #45 drops its signed-URL Part B). When #45 is
  built, its `step-16.md` must remove Part B and the signed-URL acceptance
  criteria.
- #65 (Cloudflare Tunnel) depends on this step and #45; it must not run until
  both are in place (the issue body states this explicitly).
- Docs to update: `README.md` (login + `--create-admin`), `specs/roadmap.md`
  (mark the login card), and `specs/decisions.md` (record the reversal of the
  "no user table/login yet" decision and the single-admin scope).
