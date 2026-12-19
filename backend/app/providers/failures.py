"""Words for a provider failure that are safe to send to a browser.

ADR-079 made a dead provider arrive as an event instead of a silent turn, and
ADR-081 gave that event a stage. Both left the *text* thin: the workers printed
the exception's class name, because an exception's own text is not safe to put
in a payload -- ``httpx`` renders a failing request with the base URL inside it,
and a malformed provider configuration can carry a key in its URL. Class names
are safe, but "ConnectError" tells a person nothing they can act on.

So this classifier reads the exception **class** and returns a sentence written
here. It never copies ``str(exc)``. ProviderError text is a separate case: the
adapters craft that text themselves (``providers/stt/openai_compat.py`` and
friends) and the tests in ``tests/test_provider_failures.py`` decide what may
travel in it.

Nothing here guesses *why* the provider failed. It names what the transport
reported -- unreachable, slow, an error status -- and the server log keeps the
traceback for whoever can do something about it.

The other half of the job (ADR-096) is the text the adapters write themselves. A
``ProviderError`` is allowed to be specific -- "HTTP 401 from that endpoint", "this
model is not offered here" -- because a person has to act on it, and the tests in
``tests/test_provider_failures.py`` decide what may travel in it. What must never
travel is material the adapter did not write: an exception's own text (httpx prints
the request URL, and a malformed configuration can carry a key inside it) and a
provider's error body, which relays are known to answer by echoing the request back,
``Authorization`` header included. So the adapters build their sentences from
``human_cause``/``exception_label`` and pass anything else through ``scrub_secrets``
before it joins the sentence.

Where an endpoint is named on purpose -- the operator's own address, shown to the
authenticated operator who typed it -- it stays, because an error saying "that
address is wrong" is worth more than a redacted one. What gets stripped from it is
the credential part: the user info, the query string, any key-shaped run of
characters. A secret is never in the sentence; the address is the operator's own.
"""
from __future__ import annotations

import asyncio
import re

import httpx


def human_cause(exc: BaseException, noun: str) -> str:
    """Return a short clause blaming ``noun`` ("the voice server") for ``exc``.

    Class-based on purpose: the returned string is built from this file, never
    from the exception, so a URL, a port or a key cannot ride along into an
    event that a browser will render.
    """
    cls = type(exc)
    # Timeout first: httpx.ConnectError and friends are TransportError
    # subclasses, and "took too long" is the more useful of the two sentences.
    if issubclass(cls, httpx.TimeoutException) or issubclass(
        cls, (asyncio.TimeoutError, TimeoutError)
    ):
        return f"{noun} took too long to answer"
    if issubclass(cls, httpx.ConnectError) or issubclass(cls, ConnectionError):
        return f"{noun} could not be reached"
    if issubclass(cls, httpx.HTTPStatusError):
        return f"{noun} answered an error status"
    if issubclass(cls, httpx.TransportError):
        return f"the connection to {noun} broke mid-request"
    if issubclass(cls, OSError):
        # A local engine failing on the box itself (missing weights, a bad
        # onnx file): still "could not be reached", which is what it feels like.
        return f"{noun} could not be started or reached"
    return f"{noun} failed ({cls.__name__})"


def exception_label(exc: BaseException) -> str:
    """The exception's class name and nothing else.

    ``str(exc)`` is what leaks: ``httpx.ConnectError`` carries the operating
    system's words about the address it tried, and ``httpx.HTTPStatusError``
    literally prints the request URL — "Client error '401 Unauthorized' for url
    'https://user:key@relay.example/v1/models'". The class name tells a person
    whether the transport or the server answered, which is the part that is safe to
    put in an event a browser renders or in the in-memory failure ring.
    """
    return type(exc).__name__


# Secret shapes worth killing in a sentence, whatever provider wrote it. Deliberately
# over-specific (a name= pair, a scheme://user:pass@, a known key prefix) rather than
# "any long token", so an ordinary detail line — "voice en_US-lessac-medium cached on
# disk", "model base.en loaded (cpu/int8)" — survives untouched.
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\b(authorization|proxy-authorization|x-api-key|api[-_ ]?key|"
                r"apikey|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
                r"secret[_-]?key|password|passwd|passphrase|credential)\b"
                r"(\s*[:=]\s*)([^\s,;'\"}\]]{4,})"), r"\1\2[redacted]"),
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "[redacted key]"),
    (re.compile(r"\b(sk|pk|ghp|gho|github_pat|xox[baprs]|api[_-]?key|access[_-]?key)"
                r"[_-][A-Za-z0-9_\-]{12,}"), "[redacted key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{0,}\.?[A-Za-z0-9_\-]*"),
     "[redacted token]"),
    # scheme://user:pass@host — the userinfo is the credential, the host is not
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*)://[^/\s@]+:[^/\s@]+@"), r"\1://[redacted]@"),
)
# Query strings carry keys for several relays (?key=sk-...), and the values of a
# query string are never needed to explain a failure, so they go wholesale.
_QUERY_PAIR = re.compile(r"([?&])([A-Za-z][A-Za-z0-9_\-]*)=([^&\s\"'>]{1,})")


def scrub_secrets(text: str) -> str:
    """Remove credential-looking material from provider-written text.

    Defence in depth, not the primary line: the adapters are supposed to write their
    own sentences from ``human_cause`` and ``exception_label``. This is for the text
    they cannot avoid carrying — an error body a relay answered, a status line that
    quoted the request — and for a configuration that put its key in the URL.
    """
    if not text:
        return ""
    out = str(text)
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    out = _QUERY_PAIR.sub(r"\1\2=[redacted]", out)
    return out


def provider_body(text: str, limit: int = 300) -> str:
    """A provider's error body, safe to quote and short enough to display.

    Bodies are the one place the app quotes a stranger's bytes in a message that
    reaches a screen. Some relays answer a 400 by echoing the request, headers
    included, so the body is scrubbed before it is quoted, flattened to one line
    (a stack trace or an HTML page has no business in a status chip) and capped.
    """
    if not text:
        return ""
    flat = " ".join(str(text).split())
    if len(flat) > limit:
        flat = flat[:limit] + "…"
    return scrub_secrets(flat)


def redact_url(url: str) -> str:
    """An endpoint the app names on purpose, with its credential parts removed."""
    if not url:
        return ""
    out = scrub_secrets(str(url).strip())
    if "?" in out:
        out = out.split("?", 1)[0]
    return out

