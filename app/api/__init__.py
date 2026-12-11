"""JSON API blueprint.

Everything under ``/api`` returns JSON and authenticates with a bearer token.
The legacy server-rendered UI (templates/) stays available behind
``LEGACY_UI=1`` for rollback, but is not registered by default.
"""
from ._helpers import api_bp  # noqa: F401  (re-exported for the app factory)

from . import (  # noqa: E402,F401  (imported for route registration)
    admin,
    approvals,
    auth,
    contracts,
    dashboard,
    departments,
    dictionaries,
    files,
    flows,
    groups,
    meta,
    notifications,
    templates,
)
