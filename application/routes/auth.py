"""
Login, logout, the temporary-password "set password" flow and the
Flask-Login user loader. (Part of the original "Core Setup".)
"""
from flask import render_template, redirect, url_for, request, flash, current_app, session
from flask_limiter.util import get_remote_address
from flask_login import login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from ..models import User, Organization
from ..forms import LoginForm
from ..utils import validate_password, hash_email
from main import db, login_manager, limiter
from datetime import datetime, timedelta, timezone
import secrets
from .common import routes_blueprint


# Fixed hash checked (and discarded) when a login is attempted for an email
# that doesn't exist, so check_password_hash() always runs and the response
# time can't be used to enumerate which accounts exist.
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(32))


# ****************** Set Password (temp password flow) *************
@routes_blueprint.route('/set-password', methods=['GET', 'POST'])
@limiter.limit("10 per minute", key_func=get_remote_address)
@login_required
def set_password():
    org = db.session.get(Organization, 1)
    organization_name = org.organization_name if org else 'AssistITk12'

    if request.method == 'POST':
        new_password     = request.form.get('new_password', '').strip()
        confirm_password = request.form.get('confirm_password', '').strip()

        if not new_password or not confirm_password:
            flash('Both fields are required.', 'danger')
            return render_template('change_password.html', organization_name=organization_name)

        if new_password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return render_template('change_password.html', organization_name=organization_name)

        is_valid, error_message = validate_password(new_password)
        if not is_valid:
            flash(error_message, 'danger')
            return render_template('change_password.html', organization_name=organization_name)

        current_user.password = generate_password_hash(new_password)
        current_user.must_change_password = False
        db.session.add(current_user)
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"set_password failed for user {current_user.id}: {e}", exc_info=True)
            flash('An error occurred while saving your password. Please try again.', 'danger')
            return render_template('change_password.html', organization_name=organization_name)
        flash('Password updated successfully. Welcome!', 'success')
        return redirect(url_for('routes.index'))

    return render_template('change_password.html', organization_name=organization_name)



# ****************** Login Setup *******************************
@login_manager.user_loader
def load_user(user_id):
    """
    Flask-Login user loader callback.
    Loads a user from the database for session management.
    
    Args:
        user_id (str): The user ID to load from database
        
    Returns:
        User: The User object for the specified ID
    """
    return db.session.get(User, int(user_id))


# ****************** Login Page *******************************
@routes_blueprint.route('/login', methods=['GET', 'POST'])
@limiter.limit("10 per minute", key_func=get_remote_address)
def login():
    """
    Handle user login requests.

    GET: Display the login form
    POST: Process the login form submission

    Returns:
        Response: Rendered login template or redirect to index on successful login
    """
    # Fetch organization name for display on login page
    organization = db.session.get(Organization, 1)
    organization_name = organization.organization_name if organization else "AssistITk12"

    _MAX_ATTEMPTS = 5
    _LOCKOUT_MINUTES = 15
    _GENERIC_FAILURE = 'Login failed. Please check your credentials.'

    form = LoginForm()
    if form.validate_on_submit():
        _key = current_app.config['SECRET_KEY']
        user = User.query.filter_by(email_hash=hash_email(form.email.data, _key)).first()

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        locked = bool(user and user.locked_until and user.locked_until > now)

        # Always run a hash comparison, even for a non-existent account or a
        # locked one, so response time doesn't reveal which case occurred
        # (account enumeration via timing side-channel).
        password_ok = check_password_hash(
            user.password if user else _DUMMY_PASSWORD_HASH, form.password.data
        )

        if user and not locked and password_ok and user.status == 'Active':
            # Successful login — reset lockout counters
            user.failed_login_attempts = 0
            user.locked_until = None
            db.session.commit()
            session.clear()
            session.permanent = True  # enforce PERMANENT_SESSION_LIFETIME
            login_user(user)
            if user.must_change_password:
                return redirect(url_for('routes.set_password'))
            return redirect(url_for('routes.index'))

        # Every other outcome (no such user, wrong password, inactive, locked)
        # gets the same generic message so the response can't be used to
        # enumerate which accounts exist or their current lock state.
        # Only a genuinely wrong password counts toward the lockout counter —
        # a correct password on a merely-inactive account isn't a guess.
        if user and not locked and not password_ok:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= _MAX_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=_LOCKOUT_MINUTES)
                user.failed_login_attempts = 0
            db.session.commit()
        flash(_GENERIC_FAILURE, 'danger')

    return render_template(
        'login.html',
        form=form,
        organization_name=organization_name
    )


# ****************** Logout *******************************
@routes_blueprint.route('/logout')
@login_required
def logout():
    """
    Log out the currently authenticated user.
    Redirects to the login page after logout.
    
    Returns:
        Response: Redirect to login page
    """
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('routes.login'))
