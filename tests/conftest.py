"""Test-session setup.

Most tests run against in-memory sqlite fixtures, but a few code paths reach
the default on-disk database incidentally (module import side effects, the
prompt manager's own session). In the development tree that database already
exists with a full schema, so those touches succeed silently; in a fresh clone
they hit a zero-byte file with no tables. Initialize the schema once per test
session so both behave the same. init_db is idempotent.
"""
import sys

sys.path.insert(0, ".")

from models.db import init_db

init_db()
