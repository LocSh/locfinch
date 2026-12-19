"""Where the Home Assistant connection comes from, and which source wins (ADR-094).

An HA connection is three values: the base URL, the long-lived access token, and the
domains the assistant may act on. Each can now come from **two** places — the
environment (`LF_HA_URL` / `LF_HA_TOKEN` / `LF_HA_ALLOWED_DOMAINS`) or the
`app_settings` row `home_assistant`, written by the Home & devices page.

**The saved row wins, per field.** That is the point of having the page: an expired
token or a mistyped address gets fixed in a browser, not by editing
`docker-compose.yml` and rebuilding the container. The environment stays as the
fallback, so the row can be deleted and the box still works from `.env`, and a `.env`
that already carries a working token can be paired with a URL set in the UI.

The merge is **live**, not a snapshot: `of(state)` re-reads the environment values
every time, and only the saved row is cached (it needs a DB read and a decrypt). That
matters for the rule ADR-069 already pins — a permission tightened while a confirmation
card is open still applies to it — because tightening the domains is now a request, not
a restart. `tests/test_ha_adversarial.py` proves it by narrowing the list mid-session.

The `*_source` fields exist because a setting whose origin you cannot see is a setting
you cannot debug. The footgun this round actually caught was an HA address typed into
`LF_OLLAMA_BASE_URL`, which no log could explain.

The token is Fernet-encrypted into that row through the same `SecretStore` the provider
API keys use (`secrets.py`, `credentials.enc_blob`), so a copied database or backup does
not leak it. The honest limit is the one written there: the key sits in the same data
directory, so this stops a copy leaking, not someone who can read the volume. It is
**never** returned by any route; `public()` reports its length and source only.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .ha import HAClient

log = logging.getLogger("locfinch.ha")

DB_KEY = "home_assistant"
URL_MAX = 200
MAX_DOMAINS = 24
TOKEN_MAX = 4096
DOMAIN_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
# The domains are HA's own naming; anything else (a path, a URL, a shell metacharacter)
# is not a domain and is refused rather than passed on to the tool schemas.
_ALLOWED_SCHEMES = ("http://", "https://")


@dataclass(frozen=True)
class HAConn:
    """The connection in force right now, with the source of each field."""

    url: str = ""
    token: str = ""
    domains: tuple[str, ...] = ()
    url_source: str = "none"        # "database" | "environment" | "none"
    token_source: str = "none"      # "database" | "environment" | "none"
    domains_source: str = "none"    # "database" | "environment" | "none"

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def public(self) -> dict[str, Any]:
        """What a route may return. The token value is not in here, at any length."""
        return {
            "configured": self.configured,
            "url": self.url,
            "url_source": self.url_source,
            "has_token": bool(self.token),
            "token_length": len(self.token),
            "token_source": self.token_source,
            "allowed_domains": list(self.domains),
            "domains_source": self.domains_source,
        }


@dataclass(frozen=True)
class SavedConn:
    """What the saved row says, field by field. ``None`` means the row says nothing about
    that field (absent, unreadable, or invalid — each of which logs why), so the
    environment value is used instead. An empty domain tuple is different: the operator
    chose "no devices", and that is honoured."""

    url: str | None = None
    token: str | None = None
    domains: tuple[str, ...] | None = None


def clean_url(raw: str) -> tuple[str, str]:
    """Normalise an HA base URL, or return the reason it is not one.

    Deliberately strict: this value becomes the authority for where the backend sends
    its credentials, so a URL carrying userinfo (`http://user:pass@host`), a query or
    fragment, embedded whitespace or control characters, or a non-HTTP scheme is
    refused outright instead of tidied up.
    """
    url = (raw or "").strip().rstrip("/")
    if not url:
        return "", "an address is required"
    if len(url) > URL_MAX:
        return "", f"the address is longer than {URL_MAX} characters"
    if any(ord(c) < 33 or ord(c) == 127 for c in url):
        return "", "the address contains whitespace or control characters"
    if not url.lower().startswith(_ALLOWED_SCHEMES):
        return "", 'the address must start with "http://" or "https://"'
    if "@" in url:
        return "", "the address must not contain credentials (user:pass@host)"
    if "#" in url:
        return "", "the address must not contain a fragment"
    rest = url[len("https://"):]
    hostport = rest.split("/", 1)[0]
    if not hostport:
        return "", "the address has no host"
    host, _, port = hostport.partition(":")
    if port and (not port.isdigit() or not 1 <= int(port) <= 65535):
        return "", f"invalid port {port!r}"
    return url, ""


def clean_domains(raw: list[Any]) -> tuple[tuple[str, ...], str]:
    """Validate the actuator allow-list. An empty list is a real choice: it means the
    assistant may not touch any device, and it is honoured as such."""
    out: list[str] = []
    for d in raw:
        if not isinstance(d, str) or not DOMAIN_RE.match(d):
            return (), (f"{d!r} is not a Home Assistant domain name "
                        "(lowercase letters, digits and underscore, starting with a letter)")
        if d not in out:
            out.append(d)
    if len(out) > MAX_DOMAINS:
        return (), f"at most {MAX_DOMAINS} domains may be allowed"
    return tuple(out), ""


def from_settings(settings) -> HAConn:
    """The environment's contribution, read live from the settings object."""
    url, _ = clean_url(getattr(settings, "ha_url", ""))
    token = getattr(settings, "ha_token", "")
    domains = tuple(getattr(settings, "ha_allowed_domains", ()) or ())
    return HAConn(
        url=url,
        token=token,
        domains=domains,
        url_source="environment" if url else "none",
        token_source="environment" if token else "none",
        domains_source="environment" if domains else "none",
    )


def merge(env: HAConn, saved: SavedConn | None) -> HAConn:
    """Field by field: the saved row first, the environment under it."""
    saved = saved or SavedConn()
    url = saved.url or env.url
    token = saved.token or env.token
    domains = env.domains if saved.domains is None else saved.domains
    return HAConn(
        url=url,
        token=token,
        domains=domains,
        url_source="database" if saved.url else env.url_source,
        token_source="database" if saved.token else env.token_source,
        domains_source="database" if saved.domains is not None else env.domains_source,
    )


def of(state) -> HAConn:
    """The connection in force. The environment side is re-read on every call, so a
    permission change takes effect immediately; only the saved row is cached on state."""
    return merge(from_settings(state.settings), getattr(state, "ha_saved", None))


async def read_row(db) -> dict[str, Any]:
    row = await db.fetchone("SELECT value FROM app_settings WHERE key = ?", (DB_KEY,))
    raw = row["value"] if row else ""
    if not raw:
        return {}
    try:
        doc = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("app_settings[%s] is not readable JSON; falling back to the environment values",
                    DB_KEY)
        return {}
    return doc if isinstance(doc, dict) else {}


async def read_saved(db, secrets) -> SavedConn:
    """Read and validate the saved row. Every way this can be unusable is logged with the
    reason and the fallback it caused — a silent fallback is how the LF_OLLAMA_BASE_URL
    mix-up stayed invisible for a whole session."""
    doc = await read_row(db)
    if not doc:
        return SavedConn()
    out: dict[str, Any] = {}

    raw_url = doc.get("url")
    if isinstance(raw_url, str) and raw_url.strip():
        cand, err = clean_url(raw_url)
        if err:
            log.warning("the Home Assistant address saved in the database is not usable (%s); "
                        "using the environment value instead", err)
        else:
            out["url"] = cand

    enc = doc.get("token_enc")
    if isinstance(enc, str) and enc:
        try:
            plain = secrets.decrypt(enc)
        except Exception:  # noqa: BLE001 - a Fernet failure has exactly one honest outcome
            plain = ""
            log.warning("the saved Home Assistant token cannot be decrypted — LF_SECRET_KEY or "
                        "data_dir/secret.key changed since it was saved; using the environment value")
        if plain:
            out["token"] = plain

    if "domains" in doc:
        raw_domains = doc.get("domains")
        if isinstance(raw_domains, list):
            cleaned, err = clean_domains(raw_domains)
            if err:
                log.warning("the saved Home Assistant domain list is not usable (%s); using the "
                            "environment list instead", err)
            else:
                out["domains"] = cleaned
        else:
            log.warning("the saved Home Assistant domain list is not a list; using the "
                        "environment list instead")

    return SavedConn(**out)


async def save(db, secrets, *, url: str, token: str | None,
               domains: list[str] | None, current_enc: str = "") -> dict[str, Any]:
    """Write the row. `token=None` means leave the stored secret alone; `""` clears it."""
    doc: dict[str, Any] = {"url": url}
    if token is None:
        if current_enc:
            doc["token_enc"] = current_enc
    elif token:
        doc["token_enc"] = secrets.encrypt(token)
    if domains is not None:
        doc["domains"] = list(domains)
    await db.execute(
        "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (DB_KEY, json.dumps(doc), datetime.now(timezone.utc).isoformat()),
    )
    return doc


async def clear(db) -> None:
    await db.execute("DELETE FROM app_settings WHERE key = ?", (DB_KEY,))


def build_client(cfg: HAConn) -> HAClient | None:
    return HAClient(cfg.url, cfg.token) if cfg.url else None


async def rewire(state, cfg: HAConn) -> HAConn:
    """Point the running app at a connection — no container restart.

    The previous client is closed, and that is a real cost, said plainly: a voice
    session that was mid-call on the old client will have that call fail, and
    `ha_tools` reports it as "could not be read back" rather than inventing an outcome.
    """
    old = getattr(state, "ha", None)
    state.ha = build_client(cfg)
    if old is not None and old is not state.ha:
        await old.shutdown()
        log.info("the previous Home Assistant connection has been closed")
    return cfg


def log_startup(cfg: HAConn, settings) -> None:
    """One honest line about what the box decided, and the two footguns named out loud."""
    if cfg.configured:
        log.info("Home Assistant integration enabled: %s (domains: %s; source url=%s token=%s; "
                 "WS push on first use)", cfg.url, ",".join(cfg.domains) or "(none)",
                 cfg.url_source, cfg.token_source)
        if not cfg.token:
            log.warning("Home Assistant has an address (%s, from %s) but LF_HA_TOKEN is empty and "
                        "nothing is saved on the Home & devices page: reads will be refused (401). "
                        "Set the token on the Home & devices page, or put a long-lived token in .env "
                        "as LF_HA_TOKEN — never in docker-compose.yml.",
                        cfg.url, cfg.url_source)
    elif settings.ha_token:
        log.warning("LF_HA_TOKEN is set but no Home Assistant address exists — not in the saved "
                    "settings and not in LF_HA_URL — so the integration is OFF. The variable that "
                    "turns it on is LF_HA_URL (see docs/CONFIG.md); an HA address in "
                    "LF_OLLAMA_BASE_URL is a different setting that points the LLM at the wrong server.")
    else:
        log.info("Home Assistant integration is off: no address on the Home & devices page and none "
                 "in LF_HA_URL. Set one there or in .env.")
