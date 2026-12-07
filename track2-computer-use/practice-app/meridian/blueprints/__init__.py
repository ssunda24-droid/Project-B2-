"""Blueprint registration (one module per functional area)."""

from __future__ import annotations


def register_blueprints(app) -> None:
    from . import (
        admin,
        auth,
        customers,
        dashboard,
        errors,
        help,
        invoices,
        orders,
        parts,
        reports,
        search,
        shipments,
        tickets,
    )

    for mod in (
        auth,
        dashboard,
        customers,
        parts,
        orders,
        shipments,
        invoices,
        tickets,
        reports,
        admin,
        search,
        help,
        errors,
    ):
        app.register_blueprint(mod.bp)
