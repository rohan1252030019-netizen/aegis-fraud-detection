"""Portable SQLAlchemy column types.

SQLite is the supported local-development database and PostgreSQL is the
production target. PostgreSQL-only types such as ``JSONB`` cannot be rendered
by SQLite, so the models use these portable definitions instead.
"""
from __future__ import annotations

from sqlalchemy import JSON, Uuid
from sqlalchemy.dialects.postgresql import JSONB

# Native UUID on PostgreSQL, CHAR(32) on SQLite.
GUID = Uuid

# JSONB on PostgreSQL, plain JSON elsewhere.
JSONType = JSON().with_variant(JSONB(), "postgresql")

__all__ = ["GUID", "JSONType"]
