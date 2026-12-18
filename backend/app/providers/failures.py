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
"""
from __future__ import annotations

import asyncio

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
