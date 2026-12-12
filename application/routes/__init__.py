"""
All page routes, as one Flask blueprint named 'routes' (endpoints are
'routes.<function>', e.g. url_for('routes.tickets')).

The routes are split across modules by area; importing a module registers
its routes on the shared blueprint:

    common.py        blueprint + access helpers (is_admin, is_tech_role, can_access_ticket)
    context.py       template context, notification bell, forced password change, 403 page
    auth.py          login, logout, set password, user loader
    organization.py  organization settings, SMTP config, test email
    dashboard.py     dashboard (/) and profile
    users.py         user management
    bulk_import.py   CSV / FTP import of users and sites
    admin.py         roles, sites, banner notifications, ticket titles
    tickets.py       tickets, comments, attachments
"""
from .common import routes_blueprint, is_admin, is_tech_role, can_access_ticket
from . import context, auth, organization, dashboard, users, bulk_import, admin, tickets  # noqa: F401  (registers routes)
from .bulk_import import _process_sites_rows

__all__ = ['routes_blueprint', 'is_admin', 'is_tech_role', 'can_access_ticket', '_process_sites_rows']
