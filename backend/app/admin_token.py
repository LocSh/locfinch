"""The admin token: where it comes from, and what a first run does (ADR-070).

Why this file exists. Until now an unset ``LF_ADMIN_TOKEN`` meant the admin API was
open to anything that could reach the port — and ``docker-compose.yml`` publishes 8000
on every interface, so "anything that could reach the port" meant every device on the
LAN. A warning in the log is not a security control: nobody reads the log of a box that
is working. So an unset token no longer means "no authentication"; it means "this box
has not been given a token yet", and the box answers that by making one.

The rule, and what is deliberately *not* done here:

* an explicit ``LF_ADMIN_TOKEN`` (or a real ``.env``) always wins — nothing is generated
  and nothing is overwritten;
* otherwise the token is read from ``<data_dir>/admin_token`` if it is there, and on the
  very first run a 32-byte url-safe token is generated, written atomically (a
  half-written file would poison the next start) and reused by every later start;
* unauthenticated admin access is still possible, but only when the operator asks for
  it with ``LF_ALLOW_UNAUTHENTICATED=true``. That is the dev box, and it says so in the
  log every time it serves a request (ADR-063's rate limit still applies);
* the generated value is **never** printed to the log and **never** served over HTTP.
  The log gives the path and the command that prints it
  (``python -m app.admin_token --show``), so revealing it is a deliberate act by someone
  who can already read the file — which is exactly the trust boundary the file's
  permissions are there to express.

Run this module with ``--show`` to print the token, or ``--rotate`` to replace it (both
read the settings the same way the server does, so they agree with what is in force).
"""
from __future__ import annotations

import argparse
import logging
import os
import secrets
import stat
from pathlib import Path

log = logging.getLogger("locfinch.auth")

TOKEN_FILE = "admin_token"  # under data_dir
_MIN_TOKEN_CHARS = 16  # a shorter file is a mistake, not a token
GENERATED_BYTES = 32


class AdminTokenUnreadable(Exception):
    """<data_dir>/admin_token exists but cannot be used — say so, with the fix."""


def token_path(data_dir: Path) -> Path:
    return Path(data_dir) / TOKEN_FILE


def resolve_admin_token(settings) -> tuple[str | None, str]:
    """Decide the admin token for this process. Returns ``(token, source)``.

    source is "env" (operator set one), "file" (persisted from an earlier run),
    "generated" (this run created it) or "none" (the operator opted into an
    unauthenticated box with LF_ALLOW_UNAUTHENTICATED).
    """
    explicit = (settings.admin_token or "").strip()
    if explicit:
        if len(explicit) < _MIN_TOKEN_CHARS:
            log.warning("LF_ADMIN_TOKEN is only %d characters — a short token is guessable; "
                        "use something like `openssl rand -base64 24` or leave it unset to "
                        "have one generated", len(explicit))
        return explicit, "env"

    if settings.allow_unauthenticated:
        return None, "none"

    path = token_path(Path(settings.data_dir))
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise AdminTokenUnreadable(
                f"{path} exists but cannot be read ({exc.__class__.__name__}). Fix the "
                "permissions, or set LF_ADMIN_TOKEN to the token you want, or delete the "
                "file to have a new one generated.") from exc
        if len(raw) < _MIN_TOKEN_CHARS:
            raise AdminTokenUnreadable(
                f"{path} holds a {len(raw)}-character token, which is too short to be a "
                "secret and is probably a truncated paste. Delete the file to generate a "
                "new one, or put a real token in it (or set LF_ADMIN_TOKEN).")
        return raw, "file"

    token = secrets.token_urlsafe(GENERATED_BYTES)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(token + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # best effort; not the only guard
    except OSError:
        pass
    os.replace(tmp, path)
    return token, "generated"


def posture_note(source: str, data_dir: Path) -> str:
    """The startup line for each posture. Honest about what is open and about what is not."""
    path = token_path(Path(data_dir))
    if source == "env":
        return ("admin auth: LF_ADMIN_TOKEN is set — every admin route needs that bearer "
                "token over HTTP and the control socket")
    if source == "file":
        return (f"admin auth: bearer token read from {path} — every admin route needs it "
                "over HTTP and the control socket")
    if source == "generated":
        return (f"admin auth: no LF_ADMIN_TOKEN was set, so this run generated one and "
                f"saved it to {path} (mode 0600, reused on restart). It is not printed "
                "here on purpose: print it when you need it with "
                f"`python -m app.admin_token --show` (in Docker: "
                "`docker compose exec orchestrator python -m app.admin_token --show`), "
                "or set LF_ADMIN_TOKEN yourself. Until a browser has it, the admin UI "
                "answers nothing useful: paste the token into the unlock card on the "
                "overview page (/overview) in that browser.")
    return ("admin auth: DISABLED by LF_ALLOW_UNAUTHENTICATED — anyone who can reach this "
            "port can change this box. Intended for a development machine on a trusted "
            "network only")


def main(argv: list[str] | None = None) -> int:
    from .config import Settings  # here: `--help` should not need the whole app

    ap = argparse.ArgumentParser(
        prog="python -m app.admin_token",
        description="Show or rotate the admin token the server would use (reads the same "
                    "LF_ADMIN_TOKEN / .env / <data_dir>/admin_token chain).")
    ap.add_argument("--show", action="store_true", help="print the token in force")
    ap.add_argument("--rotate", action="store_true",
                    help="write a new generated token to <data_dir>/admin_token")
    ap.add_argument("--data-dir", default=None, help="override LF_DATA_DIR for this command")
    args = ap.parse_args(argv)

    settings = Settings() if args.data_dir is None else Settings(data_dir=Path(args.data_dir))
    if args.rotate:
        if (settings.admin_token or "").strip():
            print("LF_ADMIN_TOKEN is set, so the server uses that value and not the file. "
                  "Unset LF_ADMIN_TOKEN (or fix your .env) if you want a generated file "
                  "token instead — refusing to write a file the server would ignore.")
            return 2
        token = secrets.token_urlsafe(GENERATED_BYTES)
        path = token_path(Path(settings.data_dir))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(token + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(tmp, path)
        print(f"new admin token written to {path}:")
        print(token)
        print("Restart the server to pick it up; any browser already signed in needs the "
              "new token pasted into the unlock card on the overview page (/overview).")
        return 0

    token, source = resolve_admin_token(settings)
    if token is None:
        print("This box is configured with LF_ALLOW_UNAUTHENTICATED: there is no admin "
              "token, and anyone who can reach the port is an administrator. Set "
              "LF_ALLOW_UNAUTHENTICATED=false to get one.")
        return 2
    print(f"# admin token in force (source: {source}, data_dir: {settings.data_dir})")
    print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
