"""LocFinch backend application package."""

__version__ = "0.4.0"  # cut 2026-12-17 (ADR-095, the release the maintainer asked for): this is what GET /api/v1/version and GET /api/v1/system report, and it must equal the newest released heading in CHANGELOG.md — tests/test_release_version.py fails if the two drift apart (KI-7 was this lag, and 0.4.0 is that drift closed: the public 0.3.0 tree predates ADR-069)
