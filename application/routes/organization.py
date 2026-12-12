"""
Organization settings, ticket SLA hours, and SMTP email configuration (admin only).
(Part of the original "Core Setup".)
"""
from flask import render_template, redirect, url_for, request, flash, current_app, jsonify
from flask_limiter.util import get_remote_address
from flask_login import login_required, current_user
from ..models import Organization, TicketPriority
from ..forms import OrganizationForm, EmailConfigForm, SLAConfigForm
from ..utils import encrypt_mail_password, decrypt_mail_password
from main import db, mail, limiter
from flask_mail import Message
import re
from .common import routes_blueprint, is_admin


# ****************** Update Organization Page *******************************
@routes_blueprint.route('/organization', methods=['GET', 'POST'])
@login_required
def organization():
    is_admin()
    """
    Display and process organization settings form.
    
    GET: Display the organization settings form
    POST: Process the form submission to update organization details
    
    Returns:
        Response: Rendered organization template or redirect on successful update
    """
    # Map URL paths to readable page names for navigation
    page_names = {'/organization': 'Data Integration'}
    # Get current path for navigation highlighting
    current_path = request.path
    # Get page name for display in UI
    current_page_name = page_names.get(current_path, 'Unknown Page')
    
    # Hardcoding organization_id to 1
    # NOTE: This assumes a single organization in the system
    organization_id = 1
    organization = Organization.query.get_or_404(organization_id)
    
    # Initialize form with current organization data
    form = OrganizationForm(obj=organization)

    # Initialize email config form (pre-populate from DB, but never show password)
    email_form = EmailConfigForm(obj=organization)
    email_form.mail_password.data = ''
    sla_form = _sla_form_for(organization)

    if form.validate_on_submit():
        # Check for duplicate organization names (excluding the current one)
        existing_organization = Organization.query.filter(
            Organization.organization_name == form.organization_name.data,
            Organization.id != organization.id
        ).first()

        if existing_organization:
            flash('An organization with that name already exists.', 'danger')
            return render_template('organization.html', form=form, email_form=email_form, sla_form=sla_form,
                                   organization=organization)

        # Update organization with form data
        organization.organization_name = form.organization_name.data
        organization.site_version = form.site_version.data
        db.session.commit()  # Save changes to database

        flash('Organization updated successfully!', 'success')
        return redirect(url_for('routes.organization'))

    # For GET requests or invalid form submissions, display the form
    return render_template('organization.html',
                          form=form,
                          email_form=email_form,
                          sla_form=sla_form,
                          organization=organization,
                          current_path=current_path,
                          current_page_name=current_page_name)


def _sla_form_for(organization):
    """SLA form showing the effective hours (configured, else the defaults)."""
    form = SLAConfigForm(formdata=None)  # never read another form's POST data
    for priority in TicketPriority.LABELS:
        getattr(form, f'sla_{priority}_hours').data = organization.sla_hours(priority)
    return form


# ****************** SLA Configuration *******************************
@routes_blueprint.route('/sla-config', methods=['POST'])
@login_required
def sla_config():
    """Save the hours each ticket priority has before it counts as overdue.

    Applies to tickets created (or re-prioritized) from now on; existing due
    dates are not moved.
    """
    is_admin()
    organization = Organization.query.get_or_404(1)
    sla_form = SLAConfigForm()

    if sla_form.validate_on_submit():
        organization.sla_urgent_hours = sla_form.sla_urgent_hours.data
        organization.sla_normal_hours = sla_form.sla_normal_hours.data
        organization.sla_low_hours = sla_form.sla_low_hours.data
        db.session.commit()
        flash('SLA settings updated. New targets apply to tickets created or re-prioritized from now on.', 'success')
    else:
        for field, errors in sla_form.errors.items():
            label = getattr(sla_form, field).label.text if hasattr(sla_form, field) else field
            for error in errors:
                flash(f'SLA {label}: {error}', 'danger')

    return redirect(url_for('routes.organization') + '#sla-config')


# ****************** Email Configuration *******************************
@routes_blueprint.route('/email-config', methods=['POST'])
@login_required
def email_config():
    """
    Save Flask-Mail SMTP configuration from the organization settings page.
    Updates the Organization record and immediately applies settings to the running app.
    """
    is_admin()
    organization = Organization.query.get_or_404(1)
    email_form = EmailConfigForm()

    if email_form.validate_on_submit():
        organization.mail_server = email_form.mail_server.data or None
        organization.mail_port = email_form.mail_port.data or None
        organization.mail_use_tls = email_form.mail_use_tls.data
        organization.mail_use_ssl = email_form.mail_use_ssl.data
        organization.mail_username = email_form.mail_username.data or None
        if email_form.mail_password.data:
            organization.mail_password = encrypt_mail_password(
                email_form.mail_password.data, current_app.config['SECRET_KEY']
            )
        organization.mail_default_sender = email_form.mail_default_sender.data or None
        db.session.commit()

        # Apply updated settings to the running Flask-Mail instance
        current_app.config['MAIL_SERVER'] = organization.mail_server or 'localhost'
        current_app.config['MAIL_PORT'] = organization.mail_port or 587
        current_app.config['MAIL_USE_TLS'] = bool(organization.mail_use_tls)
        current_app.config['MAIL_USE_SSL'] = bool(organization.mail_use_ssl)
        current_app.config['MAIL_USERNAME'] = organization.mail_username
        current_app.config['MAIL_PASSWORD'] = decrypt_mail_password(
            organization.mail_password or '', current_app.config['SECRET_KEY']
        )
        current_app.config['MAIL_DEFAULT_SENDER'] = organization.mail_default_sender
        mail.init_app(current_app)

        flash('Email settings updated successfully!', 'success')
    else:
        for field, errors in email_form.errors.items():
            for error in errors:
                flash(f'{field}: {error}', 'danger')

    return redirect(url_for('routes.organization'))


# ****************** Test Email *******************************
@routes_blueprint.route('/email-config/test', methods=['POST'])
@limiter.limit("10 per minute", key_func=get_remote_address)
@login_required
def test_email():
    """
    Send a test email to verify the current Flask-Mail configuration.
    Returns JSON with success/error details.
    """
    is_admin()
    recipient = request.form.get('test_recipient', '').strip()
    if not recipient:
        return jsonify({'success': False, 'message': 'Recipient email is required.'}), 400

    if not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', recipient):
        return jsonify({'success': False, 'message': 'Invalid recipient email address.'}), 400

    try:
        msg = Message(
            subject='Test Email – AssistITK12',
            recipients=[recipient],
            body=(
                'This is a test email sent from AssistITK12.\n\n'
                'Your email configuration is working correctly.\n\n'
                '— AssistITK12 System'
            )
        )
        mail.send(msg)
        current_app.logger.info(f"Test email sent to {recipient} by user {current_user.id}")
        return jsonify({'success': True, 'message': f'Test email sent to {recipient}.'})
    except Exception as e:
        current_app.logger.error(f"Test email failed: {type(e).__name__}: {e}")
        return jsonify({'success': False, 'message': 'Failed to send email. Check server logs for details.'}), 500
