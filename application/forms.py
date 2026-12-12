from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField, SelectField, TextAreaField, FieldList, FormField, BooleanField, RadioField, DateTimeField, IntegerField
from wtforms.validators import DataRequired, Email, Length, NumberRange, Optional, ValidationError
from flask_wtf.file import FileField, FileRequired, FileAllowed
from datetime import datetime
from .models import TicketStatus, TicketPriority
from .utils import normalize_device_tag

class LoginForm(FlaskForm):
    email = StringField('Email:', validators=[DataRequired(), Email()])
    password = PasswordField('Password:', validators=[DataRequired()])
    submit = SubmitField('Login')


class UserForm(FlaskForm):
    first_name = StringField('First Name:', validators=[DataRequired()])
    middle_name = StringField('Middle Name:', validators=[Optional()])
    last_name = StringField('Last Name:', validators=[DataRequired()])
    email = StringField('Email:', validators=[DataRequired(), Email()])
    role_id = SelectField('Role:', coerce=int, choices=[], validators=[DataRequired()])
    site_id = SelectField('Site:', coerce=int, choices=[], validators=[DataRequired()])
    rm_num = StringField('Room:', validators=[Optional()])
    status = SelectField('Status:',
        choices=[('Active', 'Active'), ('Inactive', 'Inactive')],
        validators=[DataRequired()]    )
    password = PasswordField('New Password:', validators=[Optional(), Length(min=12)])
    submit = SubmitField('Save User')


class RoleForm(FlaskForm):
    role_name = StringField('Role Name:', validators=[DataRequired()])
    submit = SubmitField('Save Role')


class SiteForm(FlaskForm):
    site_name = StringField('Site Name:', validators=[DataRequired()])
    site_acronyms = StringField('Site Acronym:', validators=[DataRequired()])
    site_code = StringField('Site Code:', validators=[DataRequired()])
    site_cds = StringField('CDS Code:', validators=[DataRequired()])
    site_address = StringField('Site Address:', validators=[DataRequired()])
    site_city = StringField('City:', validators=[Optional()])
    site_state = StringField('State:', validators=[Optional()])
    site_zip = StringField('Zip Code:', validators=[Optional()])
    site_type = StringField('Site Type:', validators=[DataRequired()])
    principal_first_name = StringField('Principal First Name:', validators=[Optional()])
    principal_last_name = StringField('Principal Last Name:', validators=[Optional()])
    principal_email = StringField('Principal Email:', validators=[Optional(), Email()])
    principal_phone = StringField('Principal Phone:', validators=[Optional()])
    submit = SubmitField('Save Site')


class NotificationForm(FlaskForm):
    msg_name = StringField('Message Name:', validators=[DataRequired()])
    msg_content = TextAreaField('Message:', validators=[DataRequired()])
    msg_status = RadioField('Status', choices=[('active', 'Active'), ('inactive', 'Inactive')], default='inactive', validators=[DataRequired()])
    submit = SubmitField('Save Notification Message')


class OrganizationForm(FlaskForm):
    organization_name = StringField('Organization Name', validators=[DataRequired()])
    site_version = StringField('Site Version', validators=[DataRequired()])
    submit = SubmitField('Save Settings')


class EmailConfigForm(FlaskForm):
    mail_server = StringField('SMTP Server', validators=[Optional()])
    mail_port = IntegerField('SMTP Port', validators=[Optional()])
    mail_use_tls = BooleanField('Use TLS (STARTTLS)')
    mail_use_ssl = BooleanField('Use SSL')
    mail_username = StringField('Username / Email', validators=[Optional()])
    mail_password = PasswordField('Password', validators=[Optional()])
    mail_default_sender = StringField('Default Sender Email', validators=[Optional(), Email()])
    submit_email = SubmitField('Save Email Settings')


class TicketContentForm(FlaskForm):
    user = StringField('User', render_kw={'readonly': True})  # Add User field
    content = TextAreaField('Content', validators=[DataRequired()])


def _valid_device_tag(form, field):
    try:
        normalize_device_tag(field.data)
    except ValueError as e:
        raise ValidationError(str(e))


class TicketForm(FlaskForm):
    # coerce=int so the value compares equal to Ticket.title_id (an int column).
    title_id = SelectField('Ticket Title', choices=[], coerce=int, validators=[DataRequired()])
    contents = FieldList(FormField(TicketContentForm))
    tck_status = RadioField('Status', choices=TicketStatus.CHOICES, default=TicketStatus.PENDING, validators=[DataRequired()])
    assigned_to_id = SelectField('Assign To', choices=[], coerce=int, validators=[Optional()])
    attachment = FileField('Attach Image')
    escalate = BooleanField('Escalate Ticket')
    priority = SelectField('Priority', choices=TicketPriority.CHOICES, default=TicketPriority.NORMAL, validators=[DataRequired()])
    device_tag = StringField('Device (asset tag or serial number)', validators=[Optional(), _valid_device_tag])
    submit = SubmitField('Submit')


class SLAConfigForm(FlaskForm):
    # Hours from ticket creation until it is due. 8760 h = 1 year.
    sla_urgent_hours = IntegerField('Urgent', validators=[DataRequired(), NumberRange(min=1, max=8760)])
    sla_normal_hours = IntegerField('Normal', validators=[DataRequired(), NumberRange(min=1, max=8760)])
    sla_low_hours = IntegerField('Low', validators=[DataRequired(), NumberRange(min=1, max=8760)])
    submit_sla = SubmitField('Save SLA Settings')


class TitleForm(FlaskForm):
    title_name = StringField('Ticket Name:', validators=[DataRequired()])
    submit = SubmitField('Save Ticket Name')