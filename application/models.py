from main import db  # Import db from main.py where it's initialized
from flask_login import UserMixin
from datetime import datetime, timedelta, timezone


class RoleID:
    """Fixed role IDs, seeded by installation/seed_data.py. Use these instead of bare numbers."""
    ADMIN = 1
    SPECIALIST = 2
    TECHNICIAN = 3
    TEACHER = 4
    STAFF = 5

    BUILT_IN = frozenset({ADMIN, SPECIALIST, TECHNICIAN, TEACHER, STAFF})  # can't be edited or deleted
    TECH = (SPECIALIST, TECHNICIAN)                     # "tech role" staff
    ALL_TICKETS = (ADMIN, SPECIALIST)                   # see tickets at every site
    TICKET_STAFF = (ADMIN, SPECIALIST, TECHNICIAN)      # can work tickets / be assigned


class TicketStatus:
    """Values stored in Ticket.tck_status. The number prefix keeps them in workflow order when sorted."""
    PENDING = '1-pending'
    IN_PROGRESS = '2-progress'
    COMPLETED = '3-completed'

    LABELS = {PENDING: 'Pending', IN_PROGRESS: 'In Progress', COMPLETED: 'Completed'}
    CHOICES = list(LABELS.items())  # (value, label) pairs for forms and filters


class TicketPriority:
    """Values stored in Ticket.priority, with their default SLA (hours until due)."""
    URGENT = 'urgent'
    NORMAL = 'normal'
    LOW = 'low'

    LABELS = {URGENT: 'Urgent', NORMAL: 'Normal', LOW: 'Low'}
    CHOICES = list(LABELS.items())         # (value, label), most urgent first
    RANK = {URGENT: 1, NORMAL: 2, LOW: 3}  # sort order in the ticket list
    # Used when Organization.sla_*_hours is not set. Calendar hours, not school hours.
    DEFAULT_SLA_HOURS = {URGENT: 4, NORMAL: 72, LOW: 168}


def _utcnow():
    """Return current UTC time as a naive datetime (compatible with legacy DateTime columns)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _naive_utc(dt):
    """Naive UTC version of dt (DateTime columns come back naive; new objects may be aware)."""
    if dt is not None and dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


class Organization(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    organization_name = db.Column(db.String(100), nullable=False)
    site_version = db.Column(db.String(100), nullable=False)
    organization_logo = db.Column(db.String(100), nullable=True)
    # Flask-Mail configuration
    mail_server = db.Column(db.String(255), nullable=True)
    mail_port = db.Column(db.Integer, nullable=True)
    mail_use_tls = db.Column(db.Boolean, default=False, nullable=True)
    mail_use_ssl = db.Column(db.Boolean, default=False, nullable=True)
    mail_username = db.Column(db.String(255), nullable=True)
    mail_password = db.Column(db.String(255), nullable=True)
    mail_default_sender = db.Column(db.String(255), nullable=True)
    # FTP configuration (host, username, password stored encrypted)
    ftp_host_enc = db.Column(db.String(512), nullable=True)
    ftp_port = db.Column(db.Integer, default=21, nullable=True)
    ftp_username_enc = db.Column(db.String(512), nullable=True)
    ftp_password_enc = db.Column(db.String(512), nullable=True)
    ftp_path = db.Column(db.String(512), nullable=True)
    ftp_use_tls = db.Column(db.Boolean, default=False, nullable=True)
    # FTP schedule
    ftp_schedule_enabled = db.Column(db.Boolean, default=False, nullable=True)
    ftp_schedule_hour    = db.Column(db.Integer, nullable=True)
    ftp_schedule_minute  = db.Column(db.Integer, default=0, nullable=True)
    ftp_schedule_days    = db.Column(db.String(50), default='*', nullable=True)  # '*' or 'mon,tue,...'
    ftp_last_run_at      = db.Column(db.DateTime, nullable=True)
    ftp_last_run_status  = db.Column(db.String(20), nullable=True)
    ftp_schedule_start_date = db.Column(db.Date, nullable=True)
    ftp_schedule_stop_date  = db.Column(db.Date, nullable=True)
    # SLA: hours from ticket creation until it is due, per priority.
    # NULL means TicketPriority.DEFAULT_SLA_HOURS.
    sla_urgent_hours = db.Column(db.Integer, nullable=True)
    sla_normal_hours = db.Column(db.Integer, nullable=True)
    sla_low_hours    = db.Column(db.Integer, nullable=True)

    def sla_hours(self, priority):
        """Hours allowed for a ticket of this priority (configured, else the default)."""
        configured = getattr(self, f'sla_{priority}_hours', None)
        return configured or TicketPriority.DEFAULT_SLA_HOURS.get(priority, TicketPriority.DEFAULT_SLA_HOURS[TicketPriority.NORMAL])

    @staticmethod
    def current_sla_hours(priority):
        """sla_hours() for the singleton Organization row, falling back to defaults."""
        org = db.session.get(Organization, 1)
        return org.sla_hours(priority) if org else TicketPriority.DEFAULT_SLA_HOURS[priority]


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    msg_name = db.Column(db.String(100), unique=True, nullable=False)
    msg_content = db.Column(db.String(255), nullable=False)
    msg_status = db.Column(db.String(10), nullable=False)


class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    first_name = db.Column(db.String(50), nullable=False)
    middle_name = db.Column(db.String(50), nullable=True)
    last_name = db.Column(db.String(50), nullable=False)
    email_enc  = db.Column(db.Text, nullable=False)
    email_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    status = db.Column(db.String(120), nullable=False)

    @property
    def email(self):
        from flask import current_app
        from application.utils import decrypt_mail_password
        return decrypt_mail_password(self.email_enc or '', current_app.config['SECRET_KEY'])

    @email.setter
    def email(self, value):
        from flask import current_app
        from application.utils import encrypt_mail_password, hash_email
        key = current_app.config['SECRET_KEY']
        self.email_enc = encrypt_mail_password(value or '', key)
        self.email_hash = hash_email(value or '', key)
    password = db.Column(db.String(255), nullable=False)
    must_change_password = db.Column(db.Boolean, default=False, nullable=False)
    failed_login_attempts = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime, nullable=True)
    rm_num = db.Column(db.String(45), nullable=True)
    role_id = db.Column(db.Integer, db.ForeignKey('role.id', ondelete='CASCADE'), nullable=False)
    site_id = db.Column(db.Integer, db.ForeignKey('site.id', ondelete='CASCADE'), nullable=False)

    # Timestamp of the last time this user opened the "new ticket" bell
    # dropdown. Tickets created after this (and visible to their role/site
    # scope) count as unseen. NULL means "never seen any" — everything visible
    # counts as new.
    ticket_alerts_seen_at = db.Column(db.DateTime, nullable=True)

    def get_full_name(self):
        return ' '.join(part for part in (self.first_name, self.middle_name, self.last_name) if part)
    
    @property
    def is_admin(self):
        return self.role and self.role.role_name.lower() == "admin"

    @property
    def is_tech_role(self):
        return self.role and self.role.role_name.lower() in ["specialist", "technician"]


class Role(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    role_name = db.Column(db.String(50), unique=True, nullable=False)
    users = db.relationship('User', backref='role', lazy=True)


class Site(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    site_name = db.Column(db.String(100), nullable=False, unique=True)
    site_acronyms = db.Column(db.String(36), nullable=False)
    site_cds = db.Column(db.String(100), nullable=False)
    site_code = db.Column(db.String(100), nullable=False)
    site_address = db.Column(db.String(100), nullable=False)
    site_city = db.Column(db.String(100), nullable=True)
    site_state = db.Column(db.String(50), nullable=True)
    site_zip = db.Column(db.String(10), nullable=True)
    principal_first_name = db.Column(db.String(50), nullable=True)
    principal_last_name = db.Column(db.String(50), nullable=True)
    principal_email = db.Column(db.String(120), nullable=True)
    principal_phone = db.Column(db.String(20), nullable=True)
    site_type = db.Column(db.String(100), nullable=False)
    users = db.relationship('User', backref='site', lazy=True)
    tickets = db.relationship('Ticket', back_populates='site')  # Matches the relationship in Ticket


class Ticket(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    title_id = db.Column(db.Integer, db.ForeignKey('title.id'), nullable=False)
    tck_status = db.Column(db.String(45), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=_utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, onupdate=_utcnow, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)  # User who created the ticket
    site_id = db.Column(db.Integer, db.ForeignKey('site.id'), nullable=False)  # Related site
    assigned_to_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)  # User assigned to the ticket
    escalated = db.Column(db.Integer, nullable=True, default=0) 
    priority = db.Column(db.String(10), nullable=False, default=TicketPriority.NORMAL,
                         server_default=TicketPriority.NORMAL, index=True)
    # When the ticket must be completed by: created_at + the priority's SLA hours.
    # Stored (not computed) so overdue tickets can be filtered and counted in SQL.
    due_at = db.Column(db.DateTime, nullable=True, index=True)
    # Asset tag or serial number of the device the ticket is about (optional),
    # stored normalized by utils.normalize_device_tag() so equal tags match.
    device_tag = db.Column(db.String(64), nullable=True, index=True)

    # Relationships
    user = db.relationship('User', foreign_keys=[user_id], backref='created_tickets')
    assigned_to = db.relationship('User', foreign_keys=[assigned_to_id], backref='assigned_tickets')
    title = db.relationship('Title', backref='tickets')
    contents = db.relationship('Ticket_content', back_populates='ticket', cascade='all, delete-orphan')
    site = db.relationship('Site', back_populates='tickets')
    attachments = db.relationship('Ticket_attachment', backref='ticket', lazy=True, cascade='all, delete-orphan')
    # Read-only and not cascaded: history outlives the ticket (see TicketHistory).
    history = db.relationship('TicketHistory', primaryjoin='Ticket.id == foreign(TicketHistory.ticket_id)',
                              order_by='(TicketHistory.created_at, TicketHistory.id)', viewonly=True)
    
    def apply_sla(self):
        """Set due_at from created_at and the current SLA for this ticket's priority.

        Call when the ticket is created and whenever its priority changes.
        Later changes to the SLA settings don't move existing due dates.
        """
        created = _naive_utc(self.created_at) or _utcnow()
        self.due_at = created + timedelta(hours=Organization.current_sla_hours(self.priority or TicketPriority.NORMAL))

    @property
    def is_overdue(self):
        return (self.tck_status != TicketStatus.COMPLETED and self.due_at is not None
                and _naive_utc(self.due_at) < _utcnow())

    @property
    def priority_label(self):
        return TicketPriority.LABELS.get(self.priority, (self.priority or '').title())

    @classmethod
    def overdue_clause(cls):
        """SQL condition matching overdue tickets (same rule as is_overdue)."""
        return db.and_(cls.tck_status != TicketStatus.COMPLETED,
                       cls.due_at.isnot(None),
                       cls.due_at < _utcnow())

    @classmethod
    def get_tickets_by_status(cls, status):
        return cls.query.filter_by(tck_status=status).all()

    @classmethod
    def get_tickets_assigned_to_user(cls, user_id):
        return cls.query.filter_by(assigned_to_id=user_id).all()


class Title(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title_name = db.Column(db.String(100), unique=True, nullable=False)


class Ticket_content(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey('ticket.id'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    cnt_created_at = db.Column(db.DateTime, default=_utcnow, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    # Relationship back to the Ticket model
    ticket = db.relationship('Ticket', back_populates='contents')
    user = db.relationship('User', backref='comments')


class TicketHistory(db.Model):
    """Append-only audit trail of changes to a ticket: who did what, and when.

    Values are stored as readable text snapshots ("In Progress", "Jane Doe"),
    and the actor's name is copied too, so entries stay accurate after users
    or categories are renamed or deleted. ticket_id deliberately has no
    foreign key: the trail (ending in a DELETED entry) survives when a ticket
    is deleted. Nothing in the app edits or deletes these rows.
    """
    __tablename__ = 'ticket_history'

    CREATED = 'created'
    STATUS = 'status'
    ASSIGNEE = 'assignee'
    PRIORITY = 'priority'
    ESCALATION = 'escalation'
    CATEGORY = 'category'
    DEVICE = 'device'
    DELETED = 'deleted'
    EVENT_LABELS = {CREATED: 'Created', STATUS: 'Status', ASSIGNEE: 'Assignee', PRIORITY: 'Priority',
                    ESCALATION: 'Escalation', CATEGORY: 'Category', DEVICE: 'Device', DELETED: 'Deleted'}
    SYSTEM_ACTOR = 'System'

    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='SET NULL'), nullable=True)
    actor_name = db.Column(db.String(160), nullable=False)
    event = db.Column(db.String(20), nullable=False)
    old_value = db.Column(db.String(255), nullable=True)
    new_value = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=_utcnow, nullable=False, index=True)

    user = db.relationship('User')

    @property
    def event_label(self):
        return self.EVENT_LABELS.get(self.event, self.event.title())

    @classmethod
    def record(cls, ticket_id, event, old_value=None, new_value=None, actor=None):
        """Add an entry to the session (the caller commits it with the change).

        actor is the User who made the change, or None for automatic changes.
        """
        entry = cls(
            ticket_id=ticket_id,
            event=event,
            old_value=None if old_value is None else str(old_value)[:255],
            new_value=None if new_value is None else str(new_value)[:255],
            user_id=actor.id if actor else None,
            actor_name=(actor.get_full_name() if actor else cls.SYSTEM_ACTOR)[:160],
            created_at=_utcnow(),
        )
        db.session.add(entry)
        return entry


class Ticket_attachment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey('ticket.id'), nullable=False)
    attach_image = db.Column(db.String(255), nullable=False)  # This column should exist
    uploaded_at = db.Column(db.DateTime, default=_utcnow, nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)



class BulkUploadLog(db.Model):
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    filename = db.Column(db.String(255), nullable=False)
    uploaded_at = db.Column(db.DateTime, default=_utcnow, nullable=False)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    total_records = db.Column(db.Integer, default=0)
    users_added = db.Column(db.Integer, default=0)
    users_updated = db.Column(db.Integer, default=0)
    status = db.Column(db.String(20), default='success')
    error_message = db.Column(db.Text, nullable=True)

    uploader = db.relationship('User', foreign_keys=[uploaded_by_id])
