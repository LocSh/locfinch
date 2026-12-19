"""LocFinch backend application package."""

__version__ = "0.4.1"  # cut 2026-12-18 (ADR-096, the review-driven 0.4.1 the maintainer asked for): this is what GET /api/v1/version and GET /api/v1/system report, and it must equal the newest released heading in CHANGELOG.md — tests/test_release_version.py fails if the two drift apart (KI-7 was that lag; 0.4.0 closed it, and 0.4.1 keeps it closed)
