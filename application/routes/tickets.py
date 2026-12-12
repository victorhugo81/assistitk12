"""
Tickets: list, add, edit, delete, comments, and file attachments.

Every route that reads or changes one ticket must call can_access_ticket().
"""
from flask import render_template, redirect, url_for, request, flash, abort, current_app, send_from_directory, jsonify, Response, stream_with_context
from flask_limiter.util import get_remote_address
from flask_login import login_required, current_user
from flask_paginate import Pagination, get_page_args
from ..models import User, Site, Ticket, Title, Ticket_content, Ticket_attachment, TicketHistory, RoleID, TicketStatus, TicketPriority
from ..forms import TicketForm
from ..utils import validate_file_upload, normalize_device_tag
from ..email_utils import send_ticket_notification
from main import db, limiter
from datetime import datetime, timedelta, timezone
import csv
import io
import os
from sqlalchemy import case, func
from sqlalchemy.orm import joinedload
from .common import routes_blueprint, is_admin, can_access_ticket, _new_attachment_filename


# *********************************************************************
def _tickets_visible_to_current_user():
    """Ticket query limited to what the current user may see in the ticket list.

    Must match can_access_ticket(): Admin/Specialist see every ticket,
    Technicians see tickets whose site (Ticket.site_id) is theirs, everyone
    else sees the tickets they filed. Scoping by the ticket's own site, not
    the requester's current site, keeps a ticket at its school when the
    requester later moves to another one.
    """
    query = Ticket.query
    if current_user.role_id == RoleID.TECHNICIAN:
        query = query.filter(Ticket.site_id == current_user.site_id)
    elif current_user.role_id not in RoleID.TICKET_STAFF:
        query = query.filter(Ticket.user_id == current_user.id)
    return query


def _tracked_fields(ticket):
    """{event: (raw value, readable label)} for the fields TicketHistory tracks.

    Raw values decide whether something changed; labels are what gets stored.
    """
    assignee = db.session.get(User, ticket.assigned_to_id) if ticket.assigned_to_id else None
    title = db.session.get(Title, ticket.title_id) if ticket.title_id else None
    return {
        TicketHistory.STATUS: (ticket.tck_status, TicketStatus.LABELS.get(ticket.tck_status, ticket.tck_status)),
        TicketHistory.ASSIGNEE: (ticket.assigned_to_id, assignee.get_full_name() if assignee else 'Unassigned'),
        TicketHistory.PRIORITY: (ticket.priority, TicketPriority.LABELS.get(ticket.priority, ticket.priority)),
        TicketHistory.ESCALATION: (bool(ticket.escalated), 'Escalated' if ticket.escalated else 'Not escalated'),
        TicketHistory.CATEGORY: (ticket.title_id, title.title_name if title else '(none)'),
        TicketHistory.DEVICE: (ticket.device_tag, ticket.device_tag or '(none)'),
    }


def _record_changes(ticket, before, actor):
    """Add a TicketHistory entry for each tracked field that differs from `before`."""
    after = _tracked_fields(ticket)
    for event, (old_raw, old_label) in before.items():
        new_raw, new_label = after[event]
        if new_raw != old_raw:
            TicketHistory.record(ticket.id, event, old_label, new_label, actor=actor)


# ****************** Tickets Management Page *******************************
# Query-string filters shared by the ticket list and the CSV export.
TICKET_FILTER_PARAMS = ('site_filter', 'status_filter', 'priority_filter', 'assigned_user_filter',
                        'category_filter', 'device_filter', 'created_from', 'created_to')


def _local_date_to_utc(value):
    """'YYYY-MM-DD' (a server-local calendar date) -> naive UTC datetime at local midnight, or None."""
    try:
        day = datetime.strptime(value, '%Y-%m-%d')
    except (TypeError, ValueError):
        return None
    return day.astimezone(timezone.utc).replace(tzinfo=None)  # naive -> interpreted as local time


def _filtered_tickets(args):
    """Tickets the current user may see, narrowed by the list's query-string filters.

    Invalid filter values are ignored rather than rejected, as before.
    """
    query = _tickets_visible_to_current_user()

    site_filter = args.get('site_filter', '')
    if site_filter.isdigit():
        query = query.filter(Ticket.site_id == int(site_filter))

    # 'overdue' is a pseudo-status: open and past its due time
    status_filter = args.get('status_filter', '').strip()
    if status_filter == 'overdue':
        query = query.filter(Ticket.overdue_clause())
    elif status_filter:
        query = query.filter(Ticket.tck_status == status_filter)

    priority_filter = args.get('priority_filter', '').strip()
    if priority_filter in TicketPriority.LABELS:
        query = query.filter(Ticket.priority == priority_filter)

    # Exact match on the normalized asset tag / serial
    try:
        device_filter = normalize_device_tag(args.get('device_filter', ''))
    except ValueError:
        device_filter = None
    if device_filter:
        query = query.filter(Ticket.device_tag == device_filter)

    assigned_user_filter = args.get('assigned_user_filter', '')
    if assigned_user_filter.isdigit():
        query = query.filter(Ticket.assigned_to_id == int(assigned_user_filter))

    category_filter = args.get('category_filter', '')
    if category_filter.isdigit():
        query = query.filter(Ticket.title_id == int(category_filter))

    # Created between two local dates, both inclusive
    created_from = _local_date_to_utc(args.get('created_from'))
    if created_from:
        query = query.filter(Ticket.created_at >= created_from)
    created_to = _local_date_to_utc(args.get('created_to'))
    if created_to:
        query = query.filter(Ticket.created_at < created_to + timedelta(days=1))

    return query


def _ticket_list_order():
    """Open tickets first, completed last. Among open tickets: escalated first,
    then by priority (urgent, normal, low), then the one due soonest (so
    overdue tickets rise to the top of each priority)."""
    is_open = Ticket.tck_status != TicketStatus.COMPLETED
    return [
        case((is_open, 0), else_=1),
        case((is_open & (Ticket.escalated == 1), 0), else_=1),
        case(*[(Ticket.priority == value, rank) for value, rank in TicketPriority.RANK.items()], else_=99),
        Ticket.due_at.asc(),
        Ticket.created_at.desc(),
    ]


@routes_blueprint.route('/tickets', methods=['GET'])
@login_required
def tickets():
    # Mapping paths to page names
    page_names = {'/tickets': 'Manage Tickets'}
    current_path = request.path
    current_page_name = page_names.get(current_path, 'Unknown Page')

    query = _filtered_tickets(request.args)

    # Pagination setup
    page, per_page, offset = get_page_args(page_parameter="page", per_page_parameter="per_page")
    total = query.count()
    tickets = query.order_by(*_ticket_list_order()).offset(offset).limit(per_page).all()

    # Fetch sites for the dropdown
    if current_user.role_id in RoleID.ALL_TICKETS:
        sites = Site.query.order_by(Site.site_name).all()
    else:
        sites = Site.query.filter_by(id=current_user.site_id).order_by(Site.site_name).all()

    status_choices = TicketStatus.CHOICES + [('overdue', 'Overdue')]

    # Users who can be assigned tickets (admin, specialist, technician), for the assigned-user filter in tickets.html
    assigned_users = User.query.filter(User.role_id.in_(RoleID.TICKET_STAFF)).order_by(User.first_name).all()

    # Fetch ticket titles for the category filter - tickets.html
    categories = Title.query.order_by(Title.title_name).all()

    # Pagination setup - tickets.html
    pagination = Pagination(page=page, per_page=per_page, total=total, css_framework='bootstrap5')

    # The export link carries exactly the filters applied to this list
    active_filters = {k: request.args[k] for k in TICKET_FILTER_PARAMS if request.args.get(k)}

    return render_template(
        'tickets.html',
        tickets=tickets,
        pagination=pagination,
        per_page=per_page,
        total=total,
        current_path=current_path,
        current_page_name=current_page_name,
        statuses=status_choices,
        priorities=TicketPriority.CHOICES,
        sites=sites,
        assigned_users=assigned_users,  # Pass filtered users
        categories=categories,
        active_filters=active_filters,
        can_export=current_user.role_id in RoleID.TICKET_STAFF,
    )


# ****************** Export Tickets (CSV) *******************************
EXPORT_COLUMNS = ['Ticket #', 'Created', 'Category', 'Site', 'Requester', 'Assigned To', 'Status',
                  'Priority', 'Escalated', 'Overdue', 'Due', 'Completed', 'Last Updated', 'Device']


def _csv_safe(value):
    """Neutralize spreadsheet formula injection: a cell starting with = + - @ (or a
    tab / carriage return) would run as a formula in Excel or Google Sheets."""
    if value is None:
        return ''
    text = str(value)
    if text and text[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + text
    return text


def _local_time(dt):
    """Naive UTC datetime -> 'YYYY-MM-DD HH:MM' in server-local time (same as the UI)."""
    if dt is None:
        return ''
    return dt.replace(tzinfo=timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')


@routes_blueprint.route('/tickets/export.csv', methods=['GET'])
@limiter.limit("10 per minute", key_func=get_remote_address)
@login_required
def export_tickets():
    """Download the ticket list as CSV, with the same filters and order as /tickets.

    Staff only (Admin, Specialist, Technician), limited to the tickets each one
    can see. Ticket descriptions and comments are left out: they can contain
    student information that shouldn't travel in board or district reports.
    """
    if current_user.role_id not in RoleID.TICKET_STAFF:
        abort(403)

    # When each completed ticket was last marked Completed (from ticket history;
    # blank for tickets completed before history tracking existed).
    completed_at = (db.session.query(TicketHistory.ticket_id.label('ticket_id'),
                                     func.max(TicketHistory.created_at).label('completed_at'))
                    .filter(TicketHistory.event == TicketHistory.STATUS,
                            TicketHistory.new_value == TicketStatus.LABELS[TicketStatus.COMPLETED])
                    .group_by(TicketHistory.ticket_id)
                    .subquery())

    query = (_filtered_tickets(request.args)
             .outerjoin(completed_at, completed_at.c.ticket_id == Ticket.id)
             .add_columns(completed_at.c.completed_at)
             .options(joinedload(Ticket.title), joinedload(Ticket.assigned_to),
                      joinedload(Ticket.user), joinedload(Ticket.site))
             .order_by(*_ticket_list_order()))

    current_app.logger.info(
        f"Ticket CSV export by user {current_user.id} with filters "
        f"{ {k: request.args[k] for k in TICKET_FILTER_PARAMS if request.args.get(k)} }")

    def rows():
        buffer = io.StringIO()
        writer = csv.writer(buffer)

        def flush():
            data = buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)
            return data

        # BOM so Excel opens the file as UTF-8 (accented names stay readable)
        writer.writerow(EXPORT_COLUMNS)
        yield '\ufeff' + flush()
        for ticket, completed in query.yield_per(500):
            completed = completed if ticket.tck_status == TicketStatus.COMPLETED else None
            writer.writerow([_csv_safe(v) for v in (
                ticket.id,
                _local_time(ticket.created_at),
                ticket.title.title_name if ticket.title else '',
                ticket.site.site_name if ticket.site else '',
                ticket.user.get_full_name() if ticket.user else '',
                ticket.assigned_to.get_full_name() if ticket.assigned_to else '',
                TicketStatus.LABELS.get(ticket.tck_status, ticket.tck_status),
                ticket.priority_label,
                'Yes' if ticket.escalated else 'No',
                'Yes' if ticket.is_overdue else 'No',
                _local_time(ticket.due_at),
                _local_time(completed),
                _local_time(ticket.updated_at),
                ticket.device_tag or '',
            )])
            yield flush()

    filename = f"tickets-{datetime.now().strftime('%Y-%m-%d')}.csv"
    return Response(stream_with_context(rows()), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename="{filename}"',
                             'Cache-Control': 'no-store'})







# ****************** Add Ticket Page *******************************
@routes_blueprint.route('/add_ticket', methods=['GET', 'POST'])
@login_required
def add_ticket():
    # Mapping paths to page names
    page_names = {'/add_ticket': 'New Tickets'}
    current_path = request.path
    current_page_name = page_names.get(current_path, 'Unknown Page')

    form = TicketForm()
    titles = Title.query.order_by(Title.title_name).all()  # Get all titles sorted by name
    tech_users = User.query.filter(User.role_id.in_(RoleID.TECH)).all()
    form.title_id.choices = [(title.id, title.title_name) for title in titles]
    form.assigned_to_id.choices = [(user.id, user.get_full_name()) for user in tech_users]
    
    if form.validate_on_submit():
        # Ensure site_id is set based on the logged-in user's site_id
        site_id = current_user.site_id  # Use current user's site_id directly
        # Find a user with role_id=3 in the same site to auto-assign
        assignee = User.query.filter_by(role_id=RoleID.TECHNICIAN, site_id=site_id).first()
        # Create new ticket
        ticket = Ticket(
            title_id=form.title_id.data,
            tck_status=TicketStatus.PENDING,  # Ensure it's always 'Pending'
            assigned_to_id=assignee.id if assignee else None,
            escalated = 0,
            priority=form.priority.data,  # validated against TicketPriority.CHOICES by the form
            device_tag=normalize_device_tag(form.device_tag.data),  # validated by the form
            user_id=current_user.id,
            site_id=site_id,  # Assign site_id directly from current_user
            created_at=datetime.now(timezone.utc)
        )
        ticket.apply_sla()
        db.session.add(ticket)
        db.session.flush()
        TicketHistory.record(ticket.id, TicketHistory.CREATED, new_value=(
            f"{TicketStatus.LABELS[ticket.tck_status]}, {ticket.priority_label} priority"), actor=current_user)
        if assignee:  # automatic site-technician assignment, not done by the requester
            TicketHistory.record(ticket.id, TicketHistory.ASSIGNEE, 'Unassigned', assignee.get_full_name(), actor=None)
        
    # Handle file upload
        uploaded_file = request.files.get('attachment')
        if uploaded_file and uploaded_file.filename:
            is_valid, error_message = validate_file_upload(uploaded_file)
            if not is_valid:
                flash(error_message, 'error')
                return redirect(request.url)

            file_ext = os.path.splitext(uploaded_file.filename)[1].lower()
            filename = _new_attachment_filename(ticket.id, file_ext)
            upload_folder = current_app.config['UPLOAD_ATTACHMENT']
            os.makedirs(upload_folder, exist_ok=True)
            filepath = os.path.join(upload_folder, filename)

            # Save the file to disk
            uploaded_file.save(filepath)

            # Verify the file was saved correctly
            if not os.path.exists(filepath) or os.path.getsize(filepath) == 0:
                flash('Failed to save attachment (empty file)', 'error')
                return redirect(request.url)

            # Check if this attachment already exists (prevent duplicates)
            existing_attachment = Ticket_attachment.query.filter_by(
                ticket_id=ticket.id,
                attach_image=filename
            ).first()

            if not existing_attachment:  # Only add if it doesn't exist
                new_attachment = Ticket_attachment(
                    ticket_id=ticket.id,
                    attach_image=filename,
                    uploaded_at=datetime.now(timezone.utc),
                    user_id=current_user.id
                )
                db.session.add(new_attachment)
            else:
                flash('This attachment already exists.', 'warning')

        # Add initial comment (if any)
        initial_comment = request.form.get('initial_comment')
        if initial_comment:
            new_content = Ticket_content(
                ticket_id=ticket.id,
                content=initial_comment,
                cnt_created_at=datetime.now(timezone.utc),
                user_id=current_user.id
            )
            db.session.add(new_content)

        # Commit all changes at once
        db.session.commit()
        send_ticket_notification('created', ticket, initial_comment=initial_comment or '')
        flash('Ticket created successfully!', 'success')
        return redirect(url_for('routes.tickets'))
    
    return render_template('add_ticket.html', form=form, titles=titles, priorities=TicketPriority.CHOICES,
        current_path=current_path,
        current_page_name=current_page_name
        )




@routes_blueprint.route('/download_attachment/<int:attachment_id>')
@login_required
def download_attachment(attachment_id):
    attachment = Ticket_attachment.query.get_or_404(attachment_id)
    ticket = Ticket.query.get_or_404(attachment.ticket_id)

    if not can_access_ticket(ticket):
        abort(403)

    filename = attachment.attach_image.split('/')[-1]
    upload_folder = current_app.config['UPLOAD_ATTACHMENT']

    file_path = os.path.join(upload_folder, filename)
    if not os.path.exists(file_path):
        current_app.logger.error(f"Attachment not found at: {file_path}")
        flash('File not found.', 'error')
        return redirect(url_for('routes.tickets'))

    return send_from_directory(upload_folder, filename, as_attachment=True)


# ****************** Delete attachment Page *******************************
@routes_blueprint.route('/delete_attachment/<int:attachment_id>', methods=['POST'])
@login_required
def delete_attachment(attachment_id):
    current_app.logger.info(f"Delete attachment request - Attachment ID: {attachment_id}, User: {current_user.id}")
    
    # Find attachment
    attachment = db.session.get(Ticket_attachment, attachment_id)
    if not attachment:
        flash('Attachment not found.', 'danger')
        return redirect(url_for('routes.index'))

    # Get ticket id for redirect
    ticket_id = attachment.ticket_id

    # Check permissions (site-scoped access, or whoever uploaded the attachment)
    ticket = db.session.get(Ticket, ticket_id)
    if not (can_access_ticket(ticket) or current_user.id == attachment.user_id):
        flash('You do not have permission to delete this attachment.', 'danger')
        return redirect(url_for('routes.edit_ticket', ticket_id=ticket_id))
    
    try:
        # Get filename for file deletion
        if '/' in attachment.attach_image:
            filename = attachment.attach_image.split('/')[-1]
        else:
            filename = attachment.attach_image
        
        # Get filepath
        file_path = os.path.join(current_app.config['UPLOAD_ATTACHMENT'], filename)
        current_app.logger.debug(f"Attempting to delete file: {file_path}")
        
        # Delete physical file if it exists
        if os.path.exists(file_path):
            os.remove(file_path)
            current_app.logger.info(f"File deleted successfully: {file_path}")
        
        # Delete database record
        db.session.delete(attachment)
        ticket.updated_at = datetime.now(timezone.utc)  # Update ticket timestamp
        db.session.commit()
        current_app.logger.info(f"Attachment {attachment_id} deleted from database")
        
        flash('Attachment deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error deleting attachment {attachment_id}: {str(e)}")
        flash('Error deleting attachment.', 'danger')
    
    return redirect(url_for('routes.edit_ticket', ticket_id=ticket_id))




# ****************** edit Ticket Page *******************************
@routes_blueprint.route('/edit_ticket/<int:ticket_id>', methods=['GET', 'POST'])
@login_required
def edit_ticket(ticket_id):
    current_path = request.path
    current_page_name = 'Manage Ticket'

    ticket = Ticket.query.options(db.joinedload(Ticket.contents)).get_or_404(ticket_id)

    # Permission check
    if not can_access_ticket(ticket):
        flash('You do not have permission to edit this ticket.', 'danger')
        return redirect(url_for('routes.tickets'))

    form = TicketForm(obj=ticket)
    titles = Title.query.all()
    tech_users = User.query.filter(User.role_id.in_(RoleID.TECH)).all()
    form.title_id.choices = [(title.id, title.title_name) for title in titles]
    form.assigned_to_id.choices = [(user.id, user.get_full_name()) for user in tech_users]
    form.escalate.data = ticket.escalated

    if form.validate_on_submit():
        changes_made = False

        # Capture old values before any changes for history and email notifications
        tracked_before = _tracked_fields(ticket)
        old_status = ticket.tck_status
        old_assigned_to_id = ticket.assigned_to_id
        old_escalated = bool(ticket.escalated)

        # Check for changes in ticket fields
        if ticket.title_id != form.title_id.data:
            ticket.title_id = form.title_id.data
            changes_made = True
        if ticket.tck_status != form.tck_status.data:
            ticket.tck_status = form.tck_status.data
            changes_made = True
        # Only Admin/Specialist can reassign (the only roles shown the "Assigned to" control)
        if current_user.role_id in RoleID.ALL_TICKETS and ticket.assigned_to_id != form.assigned_to_id.data:
            ticket.assigned_to_id = form.assigned_to_id.data
            changes_made = True
        if 'device_tag' in request.form:
            new_device_tag = normalize_device_tag(form.device_tag.data)  # validated by the form
            if new_device_tag != ticket.device_tag:
                ticket.device_tag = new_device_tag
                changes_made = True

        # Only Admin, Specialist, and Technician can escalate/de-escalate
        if current_user.role_id in RoleID.TICKET_STAFF:
            if 'escalate' in request.form:
                escalate_value = request.form.get('escalate') == '1'
            else:
                escalate_value = False

            if ticket.escalated != escalate_value:
                ticket.escalated = escalate_value
                changes_made = True
                flash(f'Ticket {"escalated" if ticket.escalated else "de-escalated"} successfully!', 'success')

            # Priority can only be changed by staff; changing it resets the due time
            # (created_at + the new priority's SLA).
            new_priority = request.form.get('priority')
            if new_priority in TicketPriority.LABELS and new_priority != ticket.priority:
                ticket.priority = new_priority
                ticket.apply_sla()
                changes_made = True

            
        # Handle file upload
        uploaded_file = request.files.get('attachment')
        if uploaded_file and uploaded_file.filename != '':
            is_valid, error_message = validate_file_upload(uploaded_file)
            if not is_valid:
                flash(error_message, 'error')
                return redirect(request.url)

            file_ext = os.path.splitext(uploaded_file.filename)[1].lower()
            filename = _new_attachment_filename(ticket.id, file_ext)
            upload_folder = current_app.config['UPLOAD_ATTACHMENT']
            os.makedirs(upload_folder, exist_ok=True)
            filepath = os.path.join(upload_folder, filename)
            
            try:
                uploaded_file.save(filepath)
                # Verify file was saved
                if not os.path.exists(filepath) or os.path.getsize(filepath) == 0:
                    raise Exception("File saved as 0 bytes")
                    
                new_attachment = Ticket_attachment(
                    ticket_id=ticket.id,
                    attach_image=filename,
                    uploaded_at=datetime.now(timezone.utc),
                    user_id=current_user.id
                )
                db.session.add(new_attachment)
                changes_made = True
                flash('Attachment added successfully!', 'success')
                
            except Exception as e:
                current_app.logger.error(f"File save failed for ticket {ticket.id}: {e}", exc_info=True)
                flash('Failed to save attachment. Please try again.', 'danger')
                if os.path.exists(filepath):
                    os.remove(filepath)
                return redirect(request.url)

        # Add ticket contents (text-based)
        new_comments = [
            Ticket_content(
                ticket_id=ticket.id,
                content=subform.content.data,
                cnt_created_at=datetime.now(timezone.utc),
                user_id=current_user.id
            ) for subform in form.contents.entries if subform.content.data
        ]

        if new_comments:
            db.session.add_all(new_comments)
            changes_made = True

        if changes_made:
            ticket.updated_at = datetime.now(timezone.utc)
            db.session.add(ticket)
            _record_changes(ticket, tracked_before, actor=current_user)
            db.session.commit()

            # Send email notifications for each change
            if ticket.tck_status != old_status:
                send_ticket_notification('status', ticket,
                                         old_status=old_status,
                                         new_status=ticket.tck_status)
            if ticket.assigned_to_id != old_assigned_to_id:
                new_assignee = db.session.get(User, ticket.assigned_to_id) if ticket.assigned_to_id else None
                send_ticket_notification('assigned', ticket, new_assignee=new_assignee)
            if bool(ticket.escalated) != old_escalated:
                send_ticket_notification('escalated', ticket, escalated=bool(ticket.escalated))
            if new_comments:
                send_ticket_notification('comment', ticket, commenter=current_user,
                                         comment_text=new_comments[-1].content)

            flash('Ticket updated successfully!', 'success')
        else:
            flash('No changes detected to update.', 'warning')

        return redirect(request.url)  # Stay on the same page after the changes
    # Other tickets for the same device that this user can see (repair history)
    other_device_tickets = 0
    if ticket.device_tag:
        other_device_tickets = (_tickets_visible_to_current_user()
                                .filter(Ticket.device_tag == ticket.device_tag, Ticket.id != ticket.id)
                                .count())

    return render_template('edit_ticket.html', form=form, ticket=ticket, priorities=TicketPriority.CHOICES,
        other_device_tickets=other_device_tickets,
        current_path=current_path,
        current_page_name=current_page_name
        )




# ****************** Add Comment (AJAX) *******************************
@routes_blueprint.route('/add_comment/<int:ticket_id>', methods=['POST'])
@limiter.limit("20 per minute", key_func=get_remote_address)
@login_required
def add_comment(ticket_id):
    ticket = Ticket.query.get_or_404(ticket_id)

    if not can_access_ticket(ticket):
        return jsonify({'success': False, 'message': 'Permission denied'}), 403

    content = request.form.get('content', '').strip()
    if not content:
        return jsonify({'success': False, 'message': 'Comment cannot be empty'}), 400

    try:
        comment = Ticket_content(
            ticket_id=ticket.id,
            content=content,
            cnt_created_at=datetime.now(timezone.utc),
            user_id=current_user.id
        )
        db.session.add(comment)
        ticket.updated_at = datetime.now(timezone.utc)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"add_comment failed: {e}")
        return jsonify({'success': False, 'message': 'Database error saving comment'}), 500

    send_ticket_notification('comment', ticket, commenter=current_user, comment_text=content)

    return jsonify({
        'success': True,
        'comment': {
            'author': current_user.get_full_name(),
            'date': comment.cnt_created_at.strftime('%m-%d-%Y %H:%M'),
            'content': content
        }
    })


# ****************** Delete Ticket Page *******************************
@routes_blueprint.route('/delete_ticket/<int:ticket_id>', methods=['POST'])
@login_required
def delete_ticket(ticket_id):
    is_admin()  # Ensure only admins can access this route
    ticket = Ticket.query.get_or_404(ticket_id)

    try:
        # Log ticket deletion
        current_app.logger.info(f"Deleting ticket ID: {ticket_id} by user: {current_user.id}")
        
        # Get all attachments for this ticket
        attachments = Ticket_attachment.query.filter_by(ticket_id=ticket_id).all()
        current_app.logger.debug(f"Found {len(attachments)} attachments to delete for ticket {ticket_id}")

        for attachment in attachments:
            if attachment.attach_image:
                # Extract filename safely
                filename = attachment.attach_image.split('/')[-1] if '/' in attachment.attach_image else attachment.attach_image
                
                # Construct full file path
                file_path = os.path.join(current_app.config['UPLOAD_ATTACHMENT'], filename)
                current_app.logger.debug(f"Attempting to delete file: {file_path}")
                
                # Verify and delete file
                if os.path.exists(file_path):
                    try:
                        os.remove(file_path)
                        current_app.logger.info(f"File deleted successfully: {file_path}")
                    except OSError as e:
                        current_app.logger.error(f"Error deleting file {file_path}: {str(e)}")
                        raise  # Re-raise to trigger rollback
                else:
                    current_app.logger.warning(f"File not found: {file_path} (may have been deleted already)")
                
                # Delete attachment record
                db.session.delete(attachment)
                current_app.logger.debug(f"Attachment {attachment.id} marked for deletion")

        # Delete the ticket (its history is kept, ending with this entry)
        TicketHistory.record(ticket.id, TicketHistory.DELETED,
                             old_value=f"#{ticket.id} {ticket.title.title_name if ticket.title else ''}".strip(),
                             actor=current_user)
        db.session.delete(ticket)
        db.session.commit()
        current_app.logger.info(f"Ticket {ticket_id} and attachments deleted successfully")
        
        flash('Ticket and all attachments deleted successfully', 'success')
        return redirect(url_for('routes.tickets'))
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error deleting ticket {ticket_id}: {str(e)}", exc_info=True)
        flash('An error occurred while deleting the ticket. Please try again.', 'danger')
        return redirect(url_for('routes.tickets'))
