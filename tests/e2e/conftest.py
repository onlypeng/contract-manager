"""Standalone E2E scripts live here; keep pytest from importing them.

They mutate environment variables and run top-level assertions when executed
as scripts, so default `pytest tests/` must only collect the unit tests in
`tests/` and skip this directory.
"""
collect_ignore_glob = ["*.py"]
