"""
Template context, per-request hooks and error pages shared by every page:
site-wide banner, app version, the staff ticket-notification bell, forced
password change, and the 403 page. (Part of the original "Core Setup".)
"""
from flask import render_template, redirect, url_for, request, jsonify
from flask_limiter.util import get_remote_address
from flask_login import login_required, current_user
from ..models import Notification, Ticket, RoleID
from ..utils import get_app_version
from main import db, limiter
from datetime import datetime, timezone
from .common import routes_blueprint


@routes_blueprint.app_context_processor
def inject_active_notifications():
    try:
        notifications = Notification.query.filter_by(msg_status='Active').all()
    except Exception:
        notifications = []
    return dict(active_notifications=notifications)


@routes_blueprint.app_context_processor
def inject_app_version():
    """Expose the current app version (parsed from CHANGELOG.md) to every
    template — used by the About modal in the footer."""
    return dict(app_version=get_app_version())


@routes_blueprint.app_context_processor
def inject_new_ticket_alerts():
    """
    Powers the notification bell in the top navbar: a count + short list of
    recently-created tickets the current user hasn't seen yet.

    Only meaningful for staff who handle tickets (Admin/Specialist/
    Technician) — everyone else gets empty defaults so the template can
    safely reference these variables unconditionally.
    """
    empty = dict(new_ticket_count=0, new_tickets=[])
    if not current_user.is_authenticated or not (current_user.is_admin or current_user.is_tech_role):
        return empty

    try:
        # Same visibility scope as the /tickets list: Admin/Specialist see
        # every site, Technician is scoped to their own site. Deliberately
        # includes tickets the current user created themselves — the same
        # admin/technician often both files and resolves tickets (e.g.
        # entering one from a phone call), so excluding self-created
        # tickets made the bell miss real new work.
        query = Ticket.query
        if current_user.role_id == RoleID.TECHNICIAN:
            query = query.filter(Ticket.site_id == current_user.site_id)

        if current_user.ticket_alerts_seen_at:
            query = query.filter(Ticket.created_at > current_user.ticket_alerts_seen_at)

        new_tickets = query.order_by(Ticket.created_at.desc()).limit(8).all()
        new_ticket_count = query.count()
    except Exception:
        return empty

    return dict(new_ticket_count=new_ticket_count, new_tickets=new_tickets)


# ****************** Mark ticket alerts seen (AJAX) *******************************
@routes_blueprint.route('/notifications/tickets/mark-seen', methods=['POST'])
@limiter.limit("30 per minute", key_func=get_remote_address)
@login_required
def mark_ticket_alerts_seen():
    current_user.ticket_alerts_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.session.commit()
    return jsonify({'success': True})


# ****************** Force Password Change Enforcement *************
@routes_blueprint.before_request
def enforce_password_change():
    """Redirect users with a temporary password to the set-password page before they can do anything else."""
    if current_user.is_authenticated and getattr(current_user, 'must_change_password', False):
        allowed = {'routes.set_password', 'routes.logout', 'static'}
        if request.endpoint not in allowed:
            return redirect(url_for('routes.set_password'))


# ****************** Forbidden Error Page *******************************
@routes_blueprint.app_errorhandler(403)
def forbidden_error(error):
    """
    Custom 403 error handler for the application.
    Renders a custom error page when access is forbidden.
    
    Args:
        error: The error that triggered this handler
        
    Returns:
        tuple: Rendered error template and 403 status code
    """
    return render_template('error.html'), 403
