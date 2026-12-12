"""
Shared pieces for the route modules: the blueprint and the access-control
helpers. is_admin() and is_tech_role() call abort(403); call them as the
first statement of a route body.
"""
from flask import Blueprint, abort
from flask_login import current_user
from werkzeug.utils import secure_filename
import secrets
from ..models import RoleID

# One blueprint for every route module, so endpoint names stay 'routes.<function>'.
routes_blueprint = Blueprint('routes', __name__)


# ****************** Admin *******************************
def is_admin():
    """
    Check if the current user has admin privileges.
    Abort with 403 Forbidden if the user is not an admin.
    
    """
    if not current_user.is_authenticated or current_user.role_id != RoleID.ADMIN:
        abort(403)

def is_tech_role():
    """
    Check if the current user has a technical role.
    Abort with 403 Forbidden if the user is not in a tech role.

    Technical roles are Specialist and Technician (RoleID.TECH).
    """
    if not current_user.is_authenticated or current_user.role_id not in RoleID.TECH:
        abort(403)

def _new_attachment_filename(ticket_id, file_ext):
    """Unguessable on-disk name for a ticket attachment.

    The random part means a filename can't be derived from the ticket ID and
    upload time, as an extra layer behind the private storage folder and the
    can_access_ticket() check in download_attachment.
    """
    return secure_filename(f"ticket_{ticket_id}_{secrets.token_hex(16)}{file_ext}")

def can_access_ticket(ticket):
    """
    Central authorization check for ticket detail/comment/attachment routes.

    Admins and Specialists (1, 2) can access any ticket. Technicians (3) are
    scoped to their own site — matching the filtering already applied on the
    /tickets list route — so a Technician can't reach another site's ticket
    just by guessing/incrementing the ticket_id in the URL. Everyone else may
    only access tickets they created or are assigned to.
    """
    if current_user.role_id in RoleID.ALL_TICKETS:
        return True
    if current_user.role_id == RoleID.TECHNICIAN:
        return ticket.site_id == current_user.site_id
    return current_user.id == ticket.user_id or current_user.id == ticket.assigned_to_id
