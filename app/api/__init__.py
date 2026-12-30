"""JSON API blueprint.

Everything under ``/api`` returns JSON and authenticates with a bearer token.
This is the sole UI surface; the Vue SPA in ``web/dist`` is served by the app
factory and talks exclusively to these endpoints.
"""
from ._helpers import api_bp  # noqa: F401  (re-exported for the app factory)

from . import (  # noqa: E402,F401  (imported for route registration)
    admin,
    approvals,
    auth,
    contract_tags,
    contracts,
    counterparties,
    counterparty_files,
    dashboard,
    departments,
    dictionaries,
    files,
    flows,
    groups,
    meta,
    notifications,
    payments,
    positions,
    roles,
    supplements,
    system,
    templates,
    uploads,
)
