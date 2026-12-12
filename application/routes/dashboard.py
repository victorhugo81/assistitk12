"""
Dashboard (/) with ticket stats and charts, and the user's own profile page.
"""
from flask import render_template, redirect, url_for, request, flash, current_app
from flask_login import login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from ..models import Site, Ticket, Title, RoleID, TicketStatus
from ..utils import validate_password
from main import db
from datetime import datetime
from sqlalchemy.sql import func
from .common import routes_blueprint


# *********************************************************************
# ****************** Dashboard Page *******************************
@routes_blueprint.route('/', methods=['GET', 'POST'])
@login_required
def index():
    # Mapping paths to page names
    page_names = {'/': 'Dashboard'}
    current_path = request.path
    current_page_name = page_names.get(current_path, 'Unknown Page')

    # Get the current user's details
    current_user_role = current_user.role_id
    current_user_site_id = current_user.site_id
    current_user_id = current_user.id

    # Get the current year and selected year from query parameters
    current_year = datetime.now().year
    selected_year = request.args.get('year', type=int)  # Default is None for "All Years"

    # Fetch available years dynamically from ticket data
    available_years = sorted([
        int(year[0]) for year in Ticket.query.with_entities(
            db.func.extract('year', Ticket.created_at).distinct()
        ).all()
    ], reverse=True)


    # Role-based site filtering 
    if current_user_role in RoleID.ALL_TICKETS:  # Admin or Manager
        sites = Site.query.all()
        selected_site_id = request.args.get('site_id', type=int)  # Selected site from dropdown        
    elif current_user_role == RoleID.TECHNICIAN:  # Limited user
        sites = Site.query.filter_by(id=current_user_site_id).all()
        selected_site_id = current_user_site_id
    else:  # Regular user
        sites = Site.query.filter_by(id=current_user_site_id).all()
        selected_site_id = current_user_site_id

    # Base query filter
    query_filter = []
    if selected_year:  # If a specific year is selected, filter by year
        query_filter.append(db.func.extract('year', Ticket.created_at) == selected_year)

    # Query ticket counts based on role and filters
    if current_user_role in RoleID.ALL_TICKETS:  # Admin or Manager
        if selected_site_id:  # Filter by selected site
            query_filter.append(Ticket.site_id == selected_site_id)
        pending_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.PENDING, *query_filter).count()
        in_progress_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.IN_PROGRESS, *query_filter).count()
        completed_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.COMPLETED, *query_filter).count()
    elif current_user_role == RoleID.TECHNICIAN:  # Limited user: tickets for their site
        query_filter.append(Ticket.site_id == current_user_site_id)
        pending_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.PENDING, *query_filter).count()
        in_progress_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.IN_PROGRESS, *query_filter).count()
        completed_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.COMPLETED, *query_filter).count()
    else:  # Regular user: only their own tickets
        query_filter.append(Ticket.user_id == current_user_id)
        pending_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.PENDING, *query_filter).count()
        in_progress_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.IN_PROGRESS, *query_filter).count()
        completed_count = Ticket.query.filter(Ticket.tck_status == TicketStatus.COMPLETED, *query_filter).count()

    # Calculate the total count
    total_count = pending_count + in_progress_count + completed_count

    # Open tickets past their SLA due time, with the same role/site/year scoping
    overdue_count = Ticket.query.filter(Ticket.overdue_clause(), *query_filter).count()

    # Query to get the top 5 most popular titles with filters applied
    top_titles_query = (
        db.session.query(Title.id, Title.title_name, func.count(Ticket.id).label('ticket_count'))
        .join(Ticket, Title.id == Ticket.title_id).filter(*query_filter)  # Apply the filters
        .group_by(Title.id, Title.title_name).order_by(func.count(Ticket.id).desc()).limit(5).all())

    # Add an index to the top_titles data
    top_titles = [
        {"rank": idx + 1, "title_id": title_id, "title_name": title_name, "ticket_count": ticket_count}
        for idx, (title_id, title_name, ticket_count) in enumerate(top_titles_query)
    ]

    # Initialize counts for all 12 months
    ticket_counts = {month: 0 for month in range(1, 13)}

    # Fetch tickets and count them per month
    for ticket in db.session.query(Ticket).filter(*query_filter).all():
        month = ticket.created_at.month  # Ensure this is between 1 and 12
        if 1 <= month <= 12:  # Extra safeguard
            ticket_counts[month] += 1

    # Use full month names for clarity
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    counts = [ticket_counts[month] for month in range(1, 13)]  # Ensure all 12 months are included

        # Fetch ticket counts for each weekday (Monday to Friday) for the bar chart
    weekday_counts = {day: 0 for day in range(1, 6)}  # Initialize counts for Monday to Friday
    for ticket in db.session.query(Ticket).filter(*query_filter).all():
        weekday = ticket.created_at.weekday() + 1  # Monday = 1, Sunday = 7
        if weekday in weekday_counts:
            weekday_counts[weekday] += 1

    weekdays = ["M", "T", "W", "Th", "F"]
    weekday_counts_list = [weekday_counts[day] for day in range(1, 6)]


    # Render the template with the context
    return render_template(
        'index.html',
        available_years=available_years,
        selected_year=selected_year,
        sites=sites,
        current_page_name=current_page_name,
        selected_site_id=selected_site_id,
        pending_count=pending_count,
        in_progress_count=in_progress_count,
        completed_count=completed_count,
        total_count=total_count,
        overdue_count=overdue_count,
        top_titles=top_titles,
        months=months,
        counts=counts,
        weekdays=weekdays,
        weekday_counts=weekday_counts_list
    )


# ***************************************************************
# ****************** Profile Page *******************************
@routes_blueprint.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
        # Mapping paths to page names
    page_names = {'/profile': 'My Profile'}
    # Get the current path
    current_path = request.path
    # Get the corresponding page name or default to "Unknown Page"
    current_page_name = page_names.get(current_path, 'Unknown Page')
    if request.method == 'POST':
        current_password = request.form.get('current_password')
        password = request.form.get('password')
        confirm_password = request.form.get('confirm_password')
        # Verify current password first
        if not current_password or not check_password_hash(current_user.password, current_password):
            flash('Current password is incorrect.', 'danger')
            return render_template('profile.html', user=current_user, role=current_user.role,
                current_path=current_path, current_page_name=current_page_name)
        # Validate new passwords
        if not password or not confirm_password:
            flash('Both password fields are required.', 'danger')
        elif password != confirm_password:
            flash('Passwords do not match. Please try again.', 'danger')
        else:
            # Validate password complexity
            is_valid, error_message = validate_password(password)
            if not is_valid:
                flash(error_message, 'danger')
                return render_template('profile.html', user=current_user, role=current_user.role,
                    current_path=current_path, current_page_name=current_page_name)

            # Password is valid, proceed with update
            current_user.password = generate_password_hash(password)
            current_user.must_change_password = False
            try:
                db.session.commit()
                flash('Password updated successfully!', 'success')
            except Exception as e:
                db.session.rollback()
                current_app.logger.error(f"profile password update failed for user {current_user.id}: {e}", exc_info=True)
                flash('An error occurred while updating your password. Please try again.', 'danger')
            return redirect(url_for('routes.profile'))
    role = current_user.role  # Assuming current_user has a 'role' attribute
    return render_template('profile.html', user=current_user, role=role,
        current_path=current_path, 
        current_page_name=current_page_name
    )
