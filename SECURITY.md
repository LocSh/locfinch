# Security posture and threat model — LocFinch 0.4.1

Written 2026-12-16 during the product-excellence audit (round 56), re-read against the tree released as
0.4.0 on 2026-12-17 and again against 0.4.1 on 2026-12-18. The 0.4.1 change that belongs in this
document: provider failure text — the string that reaches a screen, the stored provider detail and the
in-memory diagnostics ring — is scrubbed of credentials before it is kept, because the HTTP library puts
the request URL (and any credential inside it) into its own exception text. §3 and §10 keep the limits
that change does **not** remove: this box still has one shared admin token, and any client that can
listen to a call can currently hold that same token.

Every claim below is
either pinned by a named test in the development record or was checked against the running
container, and the parts that are **not** protected are listed in §10 rather than left
implied. Nothing here is a promise about a build you have not run: check
`GET /api/v1/system` on your own box — it reports `auth` and `auth_source`, and the
Setup page shows what that means in words.

## 1. What this box is, and who the model assumes

LocFinch is a **single-operator appliance** for one home network. There are no user
accounts, no roles and no multi-tenant boundary: one shared admin bearer token
authenticates the whole administrative surface, and every person or process holding that
token is the administrator. The trust boundary is therefore the network path to port 8000
plus the token.

The adversaries this design takes seriously:

* **A1 — a stranger on the network** (or a device on the LAN that has been taken over)
  reaching port 8000 with no credentials.
* **A2 — a browser the operator happens to visit** while the box is running: a page on
  another site trying to drive the local API or open a control socket (cross-site request
  and cross-site WebSocket).
* **A3 — the assistant itself**: the language model's tool calls going somewhere the
  operator did not authorise (Home Assistant in particular).
* **A4 — somebody who ends up with a copy of the data directory** (a backup, a stolen
  disk): does it hand over provider keys in plaintext?

A5, out of scope by design: an attacker who already holds the admin token, or who can
read/write the host filesystem or the container. At that point the box is theirs; §10
says what still helps and what does not.

## 2. Surfaces and what guards them

| Surface | Guard | Evidence |
| --- | --- | --- |
| `GET /api/v1/version`, `GET /api/v1/healthz` | public on purpose: the Setup page and the container healthcheck need them, and they expose only app name, version and event protocol | `tests/test_admin_auth_defaults.py`, live 200 from three addresses |
| every other `/api/v1/*` route | `require_admin` at **router level** on every router except health (`app/api/auth.py`) | `tests/test_admin_auth_defaults.py`, `tests/test_api_docs.py` (route inventory), live 401 sweep |
| `POST /sessions/{id}/ws-ticket` | admin bearer, and it is what ties a socket pass to a session | `tests/test_ws_security.py::test_minting_a_pass_is_admin_protected` |
| `WS /ws/control` | origin gate + single-use pass + session ownership + one socket per session (`app/ws/control.py`) | `tests/test_ws_security.py`, `backend/tools/ws_live_check.py` against the container |
| browser speech (WebRTC / `POST` audio) | same admin token as the rest of the API; there is no anonymous conversation surface | live 401 on `/api/v1/webrtc/recordings` |
| static UI (`LF_STATIC_DIR`) | served as files; the API rules above still apply to it | `app/main.py` |
| container port | published on all interfaces **by the operator's choice** (phone/tablet use) — which is only acceptable because auth is now mandatory; see §9 and §10 | `docker-compose.yml` comment, live probes below |

**Live verification (2026-12-16, this round).** Before the fix the box was open: no
`LF_ADMIN_TOKEN` in the container, port listening on `:::8000`, and an unsigned
`GET /api/v1/profiles` and `GET /api/v1/providers/configs` both returned 200. After the
rebuild: the same requests, plus `/api/v1/sessions`, `/api/v1/logs`,
`/api/v1/webrtc/recordings`, `/api/v1/system`, `/api/v1/system/hardware` and
`/api/v1/ha`, returned **401** from `127.0.0.1` and from a second address on the LAN,
while `/api/v1/version` and `/api/v1/healthz` stayed 200. One wrinkle that sweep exposed,
recorded rather than smoothed over: a **POST to a GET-only admin route** is answered `405`
by the router before the auth dependency runs — nothing moves either way, but "every admin
route answers 401 unsigned" is only true for the methods a route actually serves (that same
route GET answers 401). `GET /api/v1/system` with the token read from the volume reported
`auth: "token"`, `auth_source: "file"` — the token generated on the first run after the
change, re-read from `locfinch-data` — and `backend/tools/ws_live_check.py` then ran eight
checks over a real uvicorn socket at the LAN address: a
fresh pass opens, a spent pass is refused, a pass for session A does not open session B,
an invented pass is refused, a foreign `Origin` is refused, the legacy `?token=` address
is refused, this same address is accepted as an origin, and the create response carries no
socket credential. All eight held ("all gates hold"). Refusals reached the client as
`HTTP 403`.

## 3. Authentication (ADR-070)

The admin token is resolved once, at startup, in this order: `LF_ADMIN_TOKEN` →
`<data_dir>/admin_token` → **generated** (32 random bytes, written atomically, mode 0600
where the OS supports it, reused on restart). An unset environment variable no longer
opens the API: it produces a token. Serving admin routes with no token at all now requires
`LF_ALLOW_UNAUTHENTICATED=true`, said by name by the operator.

* The comparison is constant-time (`hmac.compare_digest`), and a missing header and a
  wrong token get the same 401 wording.
* If state is ever inconsistent (no token *and* no opt-in) the chokepoint returns **503**,
  not an open door.
* `GET /api/v1/system` reports `auth` (`token` / `dev`) and `auth_source`
  (`env` / `file` / `generated` / `none` / `unknown`) so the UI can say which posture it
  is in instead of guessing.
* The generated value is never returned by an API and never written to the log. To read
  it: `python -m app.admin_token --show` (inside the container:
  `docker compose exec orchestrator python -m app.admin_token --show`); to replace it:
  `--rotate`, which refuses to write a file the server would ignore.
* A log warning is **not** treated as a control. The startup note exists so the operator
  knows where the token came from; the control is the 401.

### Wrong-token throttle (ADR-072)

More than **10 wrong tokens per 60 s from one client address** → `429` with `Retry-After`
and a message saying how to find the real token. Deliberate boundaries:

* A request carrying **no** token is a 401 and is **not** counted. The Setup page polls
  about nine admin routes every five seconds before a token has been pasted; counting
  those would lock the operator out of the very page where the token goes.
* The **correct** token always works, even from an address already being throttled — a
  throttle must never lock out the person holding the key.
* Counting is per address, so one laptop's typos do not silence a phone — but inside the
  shipped container "address" is coarser than it sounds: on Docker's default bridge every
  request from the host arrives as the bridge gateway (`172.19.0.1` in the live run), so
  they share one bucket. The app does not enable uvicorn proxy headers, so a proxy in
  front has to be configured to preserve real clients for that rule to mean much.
* The table of addresses is capped, so the guard is not itself a memory leak.
* What it does **not** stop: a guesser who rotates source addresses (NAT, or a botnet), a
  slow guesser (9 per minute), or anyone against a generated 32-byte token, which is not
  guessable in the first place. The realistic value is against a short or reused token an
  operator typed into `.env`. There is no persistent ban across restarts — that is what a
  reverse proxy or fail2ban is for (§10).

## 4. The control socket (ADR-071)

`POST /sessions/{id}/ws-ticket` returns a single-use pass (`secrets.token_urlsafe(24)`,
30 s, popped on consumption — spending and validating are the same dictionary removal, so
replay is arithmetic rather than a check that could be forgotten). The supply of
outstanding passes is capped at 100. `POST /sessions` no longer returns a socket
credential at all.

Gate order in `app/ws/control.py`: `Origin` → pass → session ownership → session state →
socket takeover. The `Origin` rule is *this same address* or an entry of
`LF_CORS_ORIGINS` (`*` allows everything). That is deliberately looser than a fixed
allowlist so a phone or a second PC works without pairing, and it is honest about its
limit: **it stops a browser-driven attack, not a script**, because a non-browser client
sends no `Origin` at all. One socket owns a session: the older one is closed with 4409 and
does not run teardown bookkeeping for a call the live socket still carries. Inbound text
is capped at 8 KiB. The legacy `?token=<session token>` address is refused unless
`LF_WS_ALLOW_SESSION_TOKEN=true`; if you turn that on, be aware the session token then
appears in whatever records the handshake URL.

## 5. What the assistant is allowed to do (ADR-069)

The model's tool calls are the untrusted input, and `app/core/ha_tools.py` is the only
place that reads them:

* `normalize()` is the single reader. Unknown tool, unexpected argument names, a
  malformed domain/service, a domain outside the profile's allowlist, a malformed entity
  id, or **any target key hidden inside `data`** each produce an `Action` that refuses,
  with the reason kept for the UI. Targets and payload sizes are capped.
* `Action.fingerprint()` is a hash of the canonical action. The confirmation is parked
  with that fingerprint, and at approval the stored action is **revalidated** against the
  profile's current rules before anything is sent to Home Assistant. So the action you
  were shown is the action that runs, or nothing runs: a tampered or replayed approval is
  refused, and a rule tightened while a confirmation waited is honoured.
* The payload handed to Home Assistant is built only from the validated `entity_ids` and
  `data` of the approved action. Schemas declare `additionalProperties: false`.
* Tools are offered only when Home Assistant is configured **and** the model itself
  reports tool support — capability is never assumed from a model name. Three tool rounds
  per turn, and the loop stops with `finish_reason = "tool_loop_limit"`.
* **The assistant cannot widen its own reach.** It has no route to the settings API, no
  way to change `ha_allowed_domains`/`allowed_entities` (those are snapshotted from the
  profile when the session is created), and no tool that is not in the fixed three.
* Adversarial cases are tests, not intentions: see `tests/test_ha_adversarial.py`
  (entity replaced through nested data, unauthorised entity, multiple targets, malformed
  call, confirmation bypass, confirmation redirected, replayed approval, concurrent calls,
  missing permissions, Home Assistant down mid-turn).

## 6. Credentials

**Provider keys** (OpenAI-style API keys entered on the provider pages):

* Encrypted with Fernet before storage: `core/providercfg.py:_put_secret` writes
  `enc_blob` into the `credentials` table. `tests/test_provider_configs.py` reads the row
  back and asserts the plaintext is **not** in the blob and that a Fernet token
  (`gAAAAA…`) is. The key comes from `LF_SECRET_KEY`, or `<data_dir>/secret.key`
  (generated once, atomic write, 0600 where supported; a corrupt key file raises
  `SecretKeyUnreadable` with what to do about it).
* Read routes never echo secret material — only `has_credentials: true` (`_public()`).
  `PUT …/credential` refuses an empty value ("use the remove route"), `DELETE …/credential`
  deletes the row (a later reveal answers 404, not "empty but still there"), duplicating a
  configuration does **not** copy its credential, and deleting a configuration drops its
  credential too.
* Revealing is one explicit route, requires `confirm: true`, answers with
  `Cache-Control: no-store`, and the page clears the value as soon as it is shown.
* The trail is logged and never contains the value: `credential stored / shown / removed`
  for a given `kind/id`, asserted by
  `tests/test_provider_configs.py::test_credential_trail_is_logged_without_the_value`.

**The admin token** lives in `<data_dir>/admin_token` (0600 where the OS supports it) and,
in the browser, in `localStorage` under `vf_admin_token` — see §10 item 4 for why, and for
the Forget button that removes it.

**In the logs:** Home Assistant tool audits record action, targets and parameter *names*,
never values; provider service-call logs record the target and parameter names; the
credential trail records which configuration changed. Nothing prints the admin token or a
provider key. `GET /api/v1/logs` is admin-only.

**In the failure text** (0.4.1, ADR-096): an exception's own words are the leak path that was
still open, because `httpx` puts the request URL — and a key placed in that URL — into the text of
`ConnectError`/`HTTPStatusError`. Every provider failure string that reaches a screen, the stored
provider detail, or the in-memory diagnostics ring now passes through
`providers/failures.py::scrub_secrets` (authorization/api-key/bearer fields, `sk-…`, `ghp_…`, JWT
`eyJ…`, `scheme://user:pass@host`, query pairs), with `exception_label` printing the exception class
instead of the URL and `provider_body` capping quoted provider text at 300 characters. The address
survives on purpose; the credential in it does not. Pinned by `tests/test_provider_failures.py` and
re-checked inside the built image with a deliberately poisoned card. What this does not claim: it is a
deny-list net, not a parser — a credential in a shape the list does not name can still pass through.

## 7. Injection, traversal, uploads, sizes

* **SQL**: every statement in the app is a literal with `?` placeholders; the only
  f-strings near SQL are parameter values. No query text is assembled from input.
* **Path traversal**: the recordings surface allowlists both path components —
  `_SID_RE = [A-Za-z0-9_-]{1,64}` for the session directory and an exact match
  (`mic.wav` / `assistant.wav`) for the file — before anything touches the filesystem.
  Nothing else in the API takes a filesystem path.
* **Uploads**: there is **no file-upload endpoint**. Backup & Examples is the browser
  composing a JSON document from admin API reads and re-issuing admin API writes; the
  server never parses an uploaded document, so there is no ZIP-slip or archive-extract
  surface. (The consequence in the other direction: an import is a sequence of ordinary
  configuration writes, all admin-gated.)
* **Size caps**: control-socket text 8 KiB then close 1009; Home Assistant tool payload
  caps (`_MAX_TARGETS` 12, `_MAX_DATA_KEYS` 24, `_MAX_DATA_CHARS` 1200, string/list caps);
  manual service-call `data` 4000 chars (`routes_ha.py`); outstanding WS passes 100;
  tracked model pulls 32 (finished entries make room; if all are live, a 429 says so).
  Audio is not base64'd through JSON: it arrives over WebRTC or as a bounded POST.
* **Log injection**: log lines carry ids, counts and fixed wording, and the parts taken
  from input are length-truncated (`session=%s`, `%r`-style) rather than pasted raw.
* **CORS/CSRF**: the API expects a bearer header and reads no credentials from cookies, so
  a cross-site form or `fetch` from another site cannot authenticate; CORS defaults to the
  dev origin (`http://localhost:5173`). The cross-site risk that *does* exist for a local
  box — a WebSocket from a random page — is what §4's origin gate covers.

## 8. Outbound requests (SSRF)

Every URL the backend fetches comes from **operator configuration**, not from a
conversation: provider endpoints (set on the provider pages, or `LF_*` env), the Home
Assistant base URL, and the Ollama base URL. Connection tests then really contact those
endpoints — that is what makes a "Connected" badge mean something. Consequences worth
saying out loud:

* Only an authenticated admin can introduce a URL, so SSRF here means "the administrator
  points the box at a host", which is also how a LAN provider setup works.
* The model cannot introduce a URL: it has no URL-taking tool, and its Home Assistant
  calls are limited to the profile's domains and entities (§5).
* `GET /providers/discover` probes the services already configured on this box
  (Ollama/Home Assistant endpoints), not arbitrary hosts named by the caller.
* This means the box will happily dial whatever you type in a provider card. On a network
  you do not control, that is a feature you should think about before using it.

## 9. Deployment

`docker-compose.yml` publishes `8000:8000` on every interface because the operator uses a
phone and a second PC (their decision, recorded in that file's comment). That is a
reasonably good idea **only** on a network you trust, and only because §3's token is now
mandatory. Things this deployment does **not** do: terminate TLS, verify a client
certificate, bind to a single interface, drop Linux capabilities, or run as a non-root user
inside the image. To expose this beyond a trusted LAN, put it behind a reverse proxy that
does TLS and adds the rate limiting you want, or bind the published port to one address
(`127.0.0.1:8000:8000`) and reach the LAN through whatever VPN you already run.

## 10. Known limitations — read this list, it is the honest half

1. **No TLS anywhere.** The token, the WS pass, the revealed provider key and the audio
   all travel in clear text on the network. Fine on a home LAN you control, not fine on
   public Wi-Fi.
2. **One shared token, no accounts, no per-device pairing.** Anyone with the token is the
   administrator and their actions are indistinguishable from yours in the log.
3. **The token throttle is per process and per address.** It resets on restart, it does
   not follow a guesser who rotates addresses, and it does nothing to a slow guesser.
4. **The admin token sits in browser `localStorage`** (`vf_admin_token`) so the phone and
   the second PC do not have to be re-typed after every tab close. That means anybody who
   gets that browser profile gets the token, and a malicious browser extension can read
   it. The overview page has a **Forget** control that removes it; if you use a shared
   browser, use it. A `sessionStorage`-only mode was considered and not shipped, because
   with several devices and tabs open it would lock the operator out more often than it
   protects.
5. **Encryption at rest is bounded by where the key lives.** With `secret.key` and
   `admin_token` in the same data directory as the database, anyone who can read that
   directory can read everything. What the Fernet layer buys is a copy of the *database*
   (a backup, a sync folder) not leaking provider keys in plaintext.
6. **No persistent audit trail.** Logs are in-process (visible at `/logs`) and go to
   stdout; they are not signed, not durable across restarts, and not forwarded anywhere.
   For real accountability, collect container stdout.
7. **The container is not hardened**: root user inside the image, no capability drops, no
   read-only rootfs. Changing that now would break the ownership of existing
   `locfinch-data` volumes, so it is listed rather than done silently.
8. **Dependencies are scanned, but the backend is not locked.** The scan is a script now
   (`backend/tools/dep_audit.ps1`, section 11 below) and it was run on 2026-12-16 against
   four things: the three `requirements*.txt` files as they resolve today, the local
   backend venv (69 packages), the **running container's** installed set (64 packages),
   and the frontend (`npm audit`, whole tree and production-only). The first run found 12
   advisory rows in exactly **one** package: the `python:3.12-slim` base image's own
   `pip` 25.0.1 — six distinct PYSEC ids, each already fixed upstream — and nothing else
   anywhere. The image now upgrades `pip` to a pinned 26.3.1 (pip has to stay in the image,
   because the one-click provider installs of ADR-043 run it at runtime), and the re-scan
   of the rebuilt container came back with no known vulnerabilities. What is still a real
   limitation: `requirements.txt` states **floors** (`fastapi>=0.118`), not pins, so two
   builds on two days can install different versions — only the optional speech engines and
   `pip` are pinned, in the `Dockerfile`, and there is no `requirements.lock`. The frontend
   does have a genuine `package-lock.json` (lockfile v3), which is what makes `npm audit`
   mean something there. Nothing schedules or enforces a scan: run the script before a
   release, and treat a red verdict as either a fix or a line added to this list.
9. **Sessions live in memory.** A restart drops live conversations (recordings and
   transcripts on disk survive). There is no session-token revocation list because there
   is no long-lived session credential to revoke after ADR-071.
10. **Home Assistant authority is per profile, coarse by default.** Domains are the
    default scope (`light`, `switch`, `climate`, `media_player`, `scene`, `script`);
    per-entity narrowing and confirm-on-entity are opt-in per profile. A profile with no
    `allowed_entities` lets the assistant address *any* entity in those domains, and a
    targetless service call always parks a confirmation for exactly that reason.
11. **Provider "tests" are network calls you authorised.** A provider card marked
    Connected proves a real transcription/synthesis/completion round trip, which also
    means real data left the box to whatever endpoint you configured.
12. **No Content-Security-Policy** is served by the static UI, and the UI does not use a
    CSRF token (it does not need one for the bearer API, but it is one more hardening
    layer not present).

## 11. Dependency scanning, and how to run it again

`backend/tools/dep_audit.ps1` is the repeatable form of the scan described in limitation 8.
From `backend/`:

```
.\tools\dep_audit.ps1              # requirement files + the local venv + the frontend
.\tools\dep_audit.ps1 -Container   # also the container that is serving the network now
```

It creates a throwaway `backend/.venv-audit` for `pip-audit` so the test venv is never
touched by an audit tool, freezes the installed sets into `%TEMP%` (the file paths are
printed when a scan fails, so you can see exactly what was audited), runs `npm audit` twice
(whole tree, and `--omit=dev`), and exits **0 only if every scan came back clean**. Read the
exit code, not the red text: `pip-audit` writes its "No known vulnerabilities found" verdict
to stderr, so a clean run still makes PowerShell shout. The container list is audited with
`--no-deps --disable-pip` because `uvloop` (pulled in by `uvicorn[standard]`) cannot be
compiled on a Windows host, and a freeze is already fully resolved — re-resolving it here
would fail for a reason that has nothing to do with vulnerabilities.

What to do with a finding: upgrade the version in the `Dockerfile`/requirements (as the pip
26.3.1 upgrade did), rebuild, re-run with `-Container` and confirm the container itself is
clean — the host venv being clean proves nothing about what is serving your LAN. If you
choose to carry a finding, write it into section 10 with the reason, exactly as
this document carries every other unclosed item.

## 12. Reporting a problem

Open a **private** security advisory on the repository
(`https://github.com/LocSh/locfinch` → Security → Report a vulnerability) rather than a
public issue. Include the version from `GET /api/v1/version`, how the box is deployed
(compose or not, `auth_source` from `/api/v1/system` — **not** the token itself), and what
you saw. Do not paste tokens, provider keys, recordings or transcripts into a report.
