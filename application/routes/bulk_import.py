"""
Bulk import of users and sites: manual CSV upload, FTP settings, and FTP import.

Security invariants (see CLAUDE.md): validate role_id against the Role table,
never deactivate admins, and lowercase emails before hashing.
"""
from flask import render_template, redirect, url_for, request, flash, current_app
from flask_login import login_required, current_user
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename
from ..models import User, Role, Site, Organization, BulkUploadLog, RoleID
from ..utils import encrypt_mail_password, decrypt_mail_password, hash_email
from main import db, sync_org_ftp_schedule
import re, csv, secrets, ftplib, io, socket
from .common import routes_blueprint, is_admin


SITE_REQUIRED = ['site_name', 'site_acronyms', 'site_cds', 'site_code', 'site_address', 'site_type']

def _normalize_cds(raw):
    """Convert Excel scientific-notation CDS codes (e.g. '1.23457E+13') to integer strings."""
    raw = raw.strip()
    try:
        return str(int(float(raw)))
    except (ValueError, OverflowError):
        return raw


# CSV column -> Site model attribute, for the optional location/principal-contact fields
SITE_OPTIONAL_COLUMNS = {
    'sitecity': 'site_city',
    'sitestate': 'site_state',
    'sitezip': 'site_zip',
    'prnfirstn': 'principal_first_name',
    'prnlastn': 'principal_last_name',
    'email': 'principal_email',
    'phone': 'principal_phone',
}


def _process_sites_rows(rows):
    """Upsert sites from a list of CSV dicts. Returns (added, updated). Raises ValueError on bad data."""
    added = updated = 0

    # Validate all rows first (no DB interaction)
    for i, row in enumerate(rows, start=2):
        missing = [f for f in SITE_REQUIRED if not row.get(f, '').strip()]
        if missing:
            raise ValueError(f'Row {i} is missing required fields: {", ".join(missing)}')

    # Pre-fetch all matching sites in one query to avoid mid-loop auto-flush
    names = [row['site_name'].strip() for row in rows]
    site_cache = {s.site_name: s for s in Site.query.filter(Site.site_name.in_(names)).all()}

    for row in rows:
        name = row['site_name'].strip()
        cds  = _normalize_cds(row['site_cds'])
        optional_values = {attr: (row.get(col) or '').strip() or None
                            for col, attr in SITE_OPTIONAL_COLUMNS.items()}
        site = site_cache.get(name)
        if site:
            site.site_acronyms = row['site_acronyms'].strip()
            site.site_cds      = cds
            site.site_code     = row['site_code'].strip()
            site.site_address  = row['site_address'].strip()
            site.site_type     = row['site_type'].strip()
            for attr, value in optional_values.items():
                setattr(site, attr, value)
            updated += 1
        else:
            new_site = Site(
                site_name     = name,
                site_acronyms = row['site_acronyms'].strip(),
                site_cds      = cds,
                site_code     = row['site_code'].strip(),
                site_address  = row['site_address'].strip(),
                site_type     = row['site_type'].strip(),
                **optional_values,
            )
            db.session.add(new_site)
            site_cache[name] = new_site  # prevent duplicate inserts if name appears twice in CSV
            added += 1
    return added, updated


# ****************** Upload Users Page *******************************
@routes_blueprint.route('/bulk-data-upload', methods=['GET'])
@login_required
def upload_users():
    is_admin()
    log_page  = request.args.get('log_page', 1, type=int)
    per_page  = 10
    user_logs = BulkUploadLog.query.order_by(
        BulkUploadLog.uploaded_at.desc()
    ).paginate(page=log_page, per_page=per_page, error_out=False)
    org  = db.session.get(Organization, 1)
    ftp_host_plain     = ''
    ftp_username_plain = ''
    schedule_time = ''
    if org:
        key = current_app.config['SECRET_KEY']
        ftp_host_plain     = decrypt_mail_password(org.ftp_host_enc or '', key)
        ftp_username_plain = decrypt_mail_password(org.ftp_username_enc or '', key)
        if org.ftp_schedule_hour is not None:
            schedule_time = f"{org.ftp_schedule_hour:02d}:{org.ftp_schedule_minute or 0:02d}"
    return render_template('bulk_upload_data.html',
                           user_logs=user_logs,
                           org=org,
                           ftp_host_plain=ftp_host_plain,
                           ftp_username_plain=ftp_username_plain,
                           ftp_schedule_time=schedule_time,
                           current_page_name='Bulk Data Upload')


# ****************** Import Bulk Users *******************************
@routes_blueprint.route('/bulk-upload-users', methods=['POST'])
@login_required
def bulk_upload_users():
    is_admin()

    files = request.files.getlist('csvFile')
    files = [f for f in files if f and f.filename]
    if not files:
        flash('No file selected.', 'danger')
        return redirect(url_for('routes.upload_users'))

    for f in files:
        if not f.filename.lower().endswith('.csv'):
            flash(f'Invalid file: {f.filename}. Only .csv files are accepted.', 'danger')
            return redirect(url_for('routes.upload_users'))

    # Process sites.csv before users.csv
    files.sort(key=lambda f: (0 if f.filename.lower() == 'sites.csv' else 1))

    flash_messages = []

    for file in files:
        filename = secure_filename(file.filename)
        is_sites = filename.lower() == 'sites.csv'
        added = updated = total = 0

        try:
            stream = file.stream.read().decode('UTF-8')
            rows = list(csv.DictReader(stream.splitlines()))
            total = len(rows)

            if is_sites:
                added, updated = _process_sites_rows(rows)
                db.session.commit()
                db.session.add(BulkUploadLog(
                    filename=f'[Sites] {filename}',
                    uploaded_by_id=current_user.id,
                    total_records=total,
                    users_added=added,
                    users_updated=updated,
                    status='success'
                ))
                db.session.commit()
                flash_messages.append(f'Sites: {added} added, {updated} updated.')
            else:
                # Build site lookup cache and validate all rows
                csv_emails = set()
                site_cache = {}
                valid_role_ids = {r.id for r in Role.query.with_entities(Role.id).all()}
                for row in rows:
                    if not all([row.get('first_name'), row.get('last_name'), row.get('email'),
                                row.get('role_id'), row.get('site_name'), row.get('rm_num')]):
                        raise ValueError('Some rows in the CSV file are missing required fields.')
                    raw_role_id = int(row['role_id'])
                    if raw_role_id not in valid_role_ids:
                        raise ValueError(f"Row for '{row.get('email')}' has invalid role_id {raw_role_id!r}.")
                    name = row['site_name'].strip()
                    if name not in site_cache:
                        site = Site.query.filter_by(site_name=name).first()
                        if not site:
                            raise ValueError(f"Site '{name}' not found. Please verify the CSV file.")
                        site_cache[name] = site.id
                    csv_emails.add(row['email'].strip().lower())

                # Upsert users
                _bulk_key = current_app.config['SECRET_KEY']
                for row in rows:
                    site_id = site_cache[row['site_name'].strip()]
                    raw_role_id = int(row['role_id'])
                    existing_user = User.query.filter_by(email_hash=hash_email(row['email'].strip(), _bulk_key)).first()
                    if existing_user:
                        existing_user.first_name  = row['first_name']
                        existing_user.middle_name = row.get('middle_name') or None
                        existing_user.last_name   = row['last_name']
                        existing_user.rm_num      = row.get('rm_num') or existing_user.rm_num
                        existing_user.role_id     = raw_role_id
                        existing_user.site_id     = site_id
                        existing_user.status      = row.get('status') or 'Active'
                        updated += 1
                    else:
                        db.session.add(User(
                            first_name=row['first_name'],
                            middle_name=row.get('middle_name') or None,
                            last_name=row['last_name'],
                            email=row['email'].strip(),
                            status=row.get('status') or 'Active',
                            password=generate_password_hash(secrets.token_urlsafe(16)),
                            must_change_password=True,
                            rm_num=row.get('rm_num') or None,
                            role_id=raw_role_id,
                            site_id=site_id
                        ))
                        added += 1

                # Flush pending inserts/updates, then deactivate absent users.
                # Admin accounts (role_id=1) are excluded to prevent accidental lockout.
                db.session.flush()
                csv_email_hashes = {hash_email(e, _bulk_key) for e in csv_emails}
                deactivated = User.query.filter(
                    User.status == 'Active',
                    User.role_id != RoleID.ADMIN,
                    ~User.email_hash.in_(csv_email_hashes)
                ).update({'status': 'Inactive'}, synchronize_session=False)

                db.session.commit()
                db.session.add(BulkUploadLog(
                    filename=filename,
                    uploaded_by_id=current_user.id,
                    total_records=total,
                    users_added=added,
                    users_updated=updated,
                    status='success'
                ))
                db.session.commit()
                msg = f'Users: {added} added, {updated} updated.'
                if deactivated:
                    msg += f' {deactivated} marked Inactive (not in file).'
                flash_messages.append(msg)

        except ValueError as e:
            db.session.rollback()
            db.session.add(BulkUploadLog(
                filename=f'[Sites] {filename}' if is_sites else filename,
                uploaded_by_id=current_user.id,
                total_records=total,
                users_added=added,
                users_updated=updated,
                status='error',
                error_message=str(e)
            ))
            db.session.commit()
            flash(f'Error processing {filename}: {e}', 'danger')
            return redirect(url_for('routes.upload_users'))
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Bulk upload failed for {filename}: {e}", exc_info=True)
            db.session.add(BulkUploadLog(
                filename=f'[Sites] {filename}' if is_sites else filename,
                uploaded_by_id=current_user.id,
                total_records=total,
                users_added=added,
                users_updated=updated,
                status='error',
                error_message=str(e)
            ))
            db.session.commit()
            flash(f'An unexpected error occurred while processing {filename}.', 'danger')
            return redirect(url_for('routes.upload_users'))

    if flash_messages:
        flash(' | '.join(flash_messages), 'success')

    return redirect(url_for('routes.upload_users'))


# ****************** FTP Bulk Upload Users *******************************
@routes_blueprint.route('/ftp-settings/save', methods=['POST'])
@login_required
def ftp_save_settings():
    """Save FTP credentials and schedule settings into the Organization record."""
    is_admin()
    org = Organization.query.get_or_404(1)
    key = current_app.config['SECRET_KEY']

    # --- Credentials ---
    raw_host = re.sub(r'^ftps?://', '', request.form.get('ftp_host', '').strip(), flags=re.IGNORECASE)
    username = request.form.get('ftp_username', '').strip()
    password = request.form.get('ftp_password', '').strip()
    if raw_host:
        org.ftp_host_enc = encrypt_mail_password(raw_host, key)
    if username:
        org.ftp_username_enc = encrypt_mail_password(username, key)
    if password:
        org.ftp_password_enc = encrypt_mail_password(password, key)
    org.ftp_port    = int(request.form.get('ftp_port') or 21)
    org.ftp_path    = request.form.get('ftp_path', '').strip() or None
    org.ftp_use_tls = request.form.get('ftp_use_tls') == 'on'

    # --- Schedule ---
    schedule_enabled = request.form.get('ftp_schedule_enabled') == 'on'
    org.ftp_schedule_enabled = schedule_enabled
    if schedule_enabled:
        schedule_time = (request.form.get('ftp_schedule_time') or '00:00').strip()
        try:
            hour, minute = map(int, schedule_time.split(':'))
        except ValueError:
            hour, minute = 0, 0
        days_list = request.form.getlist('ftp_schedule_days')
        all_days  = {'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'}
        org.ftp_schedule_hour   = hour
        org.ftp_schedule_minute = minute
        org.ftp_schedule_days   = '*' if not days_list or set(days_list) >= all_days else ','.join(days_list)

    from datetime import date as _date
    for attr, field in [('ftp_schedule_start_date', 'ftp_schedule_start_date'),
                        ('ftp_schedule_stop_date',  'ftp_schedule_stop_date')]:
        raw = request.form.get(field, '').strip()
        try:
            setattr(org, attr, _date.fromisoformat(raw) if raw else None)
        except ValueError:
            setattr(org, attr, None)

    db.session.add(org)
    db.session.commit()

    # Apply now if this worker runs the scheduler; otherwise the scheduler's
    # process picks the change up from the DB within a minute.
    sync_org_ftp_schedule()

    if schedule_enabled:
        flash('FTP settings and schedule saved.', 'success')
    else:
        flash('FTP settings saved. Schedule disabled.', 'success')

    if not org.ftp_use_tls:
        flash(
            'Warning: FTPS ("Use TLS") is disabled. Plain FTP transmits credentials '
            'and student/staff data in cleartext over the network. Enable "Use TLS" '
            'unless this connection is on a fully trusted private network.',
            'warning'
        )

    return redirect(url_for('routes.upload_users') + '?tab=ftp')


@routes_blueprint.route('/ftp-upload-users', methods=['POST'])
@login_required
def ftp_bulk_upload_users():
    is_admin()

    ftp_host     = re.sub(r'^ftps?://', '', request.form.get('ftp_host', '').strip(), flags=re.IGNORECASE)
    ftp_port     = request.form.get('ftp_port', '21').strip()
    ftp_username = request.form.get('ftp_username', '').strip()
    ftp_path     = request.form.get('ftp_path', '').strip()
    use_tls      = request.form.get('ftp_use_tls') == 'on'
    ftp_password = request.form.get('ftp_password', '').strip()

    # Fall back to saved org credentials (decrypt) if form fields are blank
    org = db.session.get(Organization, 1)
    if org:
        key = current_app.config['SECRET_KEY']
        if not ftp_host and org.ftp_host_enc:
            ftp_host = decrypt_mail_password(org.ftp_host_enc, key)
        if not ftp_username and org.ftp_username_enc:
            ftp_username = decrypt_mail_password(org.ftp_username_enc, key)
        if not ftp_password and org.ftp_password_enc:
            ftp_password = decrypt_mail_password(org.ftp_password_enc, key)
        ftp_path = ftp_path or (org.ftp_path or '')
        ftp_port = ftp_port or str(org.ftp_port or 21)
        use_tls  = use_tls  or bool(org.ftp_use_tls)

    if not all([ftp_host, ftp_username, ftp_path]):
        flash('FTP host, username, and remote directory are required.', 'danger')
        return redirect(url_for('routes.upload_users') + '?tab=ftp')

    try:
        port = int(ftp_port)
    except ValueError:
        flash('FTP port must be a valid number.', 'danger')
        return redirect(url_for('routes.upload_users') + '?tab=ftp')

    # Normalise: if the stored path still has a .csv filename (old format), strip it
    if ftp_path.lower().endswith('.csv'):
        import posixpath as _pp
        ftp_path = _pp.dirname(ftp_path)
    ftp_dir = ftp_path.rstrip('/')
    users_path = f'{ftp_dir}/users.csv'
    sites_path = f'{ftp_dir}/sites.csv'

    users_added = users_updated = total_records = 0
    sites_added = sites_updated = sites_total = 0

    try:
        ftp = ftplib.FTP_TLS() if use_tls else ftplib.FTP()
        ftp.connect(ftp_host, port, timeout=30)
        ftp.login(ftp_username, ftp_password)
        if use_tls:
            ftp.prot_p()

        # --- Download and process sites.csv first ---
        sites_buf = io.BytesIO()
        try:
            ftp.retrbinary(f'RETR {sites_path}', sites_buf.write)
            sites_buf.seek(0)
            site_rows   = list(csv.DictReader(sites_buf.read().decode('utf-8').splitlines()))
            sites_total = len(site_rows)
            sites_added, sites_updated = _process_sites_rows(site_rows)
            db.session.commit()
            db.session.add(BulkUploadLog(
                filename='[FTP Sites] sites.csv',
                uploaded_by_id=current_user.id,
                total_records=sites_total,
                users_added=sites_added,
                users_updated=sites_updated,
                status='success'
            ))
            db.session.commit()
        except ftplib.error_perm:
            pass  # sites.csv not found on server — skip silently

        # --- Download and process users.csv ---
        user_buf = io.BytesIO()
        ftp.retrbinary(f'RETR {users_path}', user_buf.write)
        ftp.quit()

        user_buf.seek(0)
        rows = list(csv.DictReader(user_buf.read().decode('UTF-8').splitlines()))
        total_records = len(rows)

        # First pass: validate all rows and collect emails
        csv_emails = set()
        valid_role_ids = {r.id for r in Role.query.with_entities(Role.id).all()}
        for row in rows:
            if not all([row.get('first_name'), row.get('last_name'), row.get('email'),
                        row.get('role_id'), row.get('site_name'), row.get('rm_num')]):
                raise ValueError('Some rows in the CSV file are missing required fields.')
            raw_role_id = int(row['role_id'])
            if raw_role_id not in valid_role_ids:
                raise ValueError(f"Row for '{row.get('email')}' has invalid role_id {raw_role_id!r}.")
            site = Site.query.filter_by(site_name=row['site_name']).first()
            if not site:
                raise ValueError(f"Site '{row['site_name']}' not found. Please verify the CSV file.")
            csv_emails.add(row['email'].strip().lower())

        # Second pass: upsert users
        for row in rows:
            raw_role_id = int(row['role_id'])
            site = Site.query.filter_by(site_name=row['site_name']).first()
            existing_user = User.query.filter_by(email_hash=hash_email(row['email'].strip(), key)).first()
            if existing_user:
                existing_user.first_name  = row['first_name']
                existing_user.middle_name = row.get('middle_name') or None
                existing_user.last_name   = row['last_name']
                existing_user.rm_num      = row.get('rm_num') or existing_user.rm_num
                existing_user.role_id     = raw_role_id
                existing_user.site_id     = site.id
                existing_user.status      = row.get('status') or 'Active'
                users_updated += 1
            else:
                db.session.add(User(
                    first_name=row['first_name'],
                    middle_name=row.get('middle_name', None),
                    last_name=row['last_name'],
                    email=row['email'].strip(),
                    status=row.get('status', 'Active'),
                    password=generate_password_hash(secrets.token_urlsafe(16)),
                    must_change_password=True,
                    rm_num=row.get('rm_num', None),
                    role_id=raw_role_id,
                    site_id=site.id
                ))
                users_added += 1

        # Third pass: deactivate users absent from the CSV.
        # Admin accounts (role_id=1) are excluded to prevent accidental lockout.
        users_deactivated = 0
        ftp_csv_hashes = {hash_email(e, key) for e in csv_emails}
        for user in User.query.filter(User.status == 'Active', User.role_id != RoleID.ADMIN).all():
            if user.email_hash not in ftp_csv_hashes:
                user.status = 'Inactive'
                users_deactivated += 1

        db.session.commit()

        db.session.add(BulkUploadLog(
            filename='[FTP] users.csv',
            uploaded_by_id=current_user.id,
            total_records=total_records,
            users_added=users_added,
            users_updated=users_updated,
            status='success'
        ))
        db.session.commit()

        msg = f'FTP import successful: {users_added} users added, {users_updated} updated.'
        if users_deactivated:
            msg += f' {users_deactivated} marked Inactive (not in file).'
        if sites_total:
            msg += f' Sites: {sites_added} added, {sites_updated} updated.'
        flash(msg, 'success')

    except (ftplib.Error, OSError, EOFError, UnicodeDecodeError, ValueError) as e:
        db.session.rollback()
        if isinstance(e, socket.gaierror):
            friendly = f"Cannot reach FTP host '{ftp_host}'. Check that the hostname is correct and the server is reachable."
        elif isinstance(e, ConnectionRefusedError):
            friendly = f"Connection refused by '{ftp_host}:{port}'. Check the port number and that the FTP service is running."
        elif isinstance(e, TimeoutError):
            friendly = f"Connection to '{ftp_host}' timed out. The server may be down or blocked by a firewall."
        elif isinstance(e, ftplib.error_perm):
            msg_lower = str(e)
            if any(code in msg_lower for code in ('530', '331', '332')):
                friendly = 'FTP login failed. Check your username and password.'
            else:
                friendly = f'FTP error: {e}'
        else:
            friendly = str(e)
        try:
            db.session.add(BulkUploadLog(
                filename='[FTP] users.csv',
                uploaded_by_id=current_user.id,
                total_records=total_records,
                users_added=users_added,
                users_updated=users_updated,
                status='error',
                error_message=friendly
            ))
            db.session.commit()
        except Exception:
            db.session.rollback()
        flash(friendly, 'danger')

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'FTP bulk upload unexpected error: {e}', exc_info=True)
        flash('An unexpected error occurred during the FTP import.', 'danger')

    return redirect(url_for('routes.upload_users'))


# ****************** Bulk Upload Sites (CSV) *******************************
@routes_blueprint.route('/bulk-upload-sites', methods=['POST'])
@login_required
def bulk_upload_sites():
    is_admin()

    if 'csvFile' not in request.files:
        flash('No file selected.', 'danger')
        return redirect(url_for('routes.upload_users') + '?tab=sites')

    file = request.files['csvFile']
    if not file or file.filename == '':
        flash('No file selected.', 'danger')
        return redirect(url_for('routes.upload_users') + '?tab=sites')

    if not file.filename.lower().endswith('.csv'):
        flash('Invalid file format. Please upload a CSV file.', 'danger')
        return redirect(url_for('routes.upload_users') + '?tab=sites')

    sites_added = sites_updated = total_records = 0
    filename = secure_filename(file.filename)

    try:
        stream = file.read().decode('utf-8')
        rows = list(csv.DictReader(stream.splitlines()))
        total_records = len(rows)
        if total_records == 0:
            flash('The CSV file is empty.', 'warning')
            return redirect(url_for('routes.upload_users') + '?tab=sites')

        sites_added, sites_updated = _process_sites_rows(rows)
        db.session.commit()

        db.session.add(BulkUploadLog(
            filename=f'[Sites] {filename}',
            uploaded_by_id=current_user.id,
            total_records=total_records,
            users_added=sites_added,
            users_updated=sites_updated,
            status='success'
        ))
        db.session.commit()
        flash(f'Sites import successful: {sites_added} added, {sites_updated} updated.', 'success')

    except UnicodeDecodeError as e:
        db.session.rollback()
        current_app.logger.error(f"Sites CSV encoding error for {filename}: {e}", exc_info=True)
        db.session.add(BulkUploadLog(
            filename=f'[Sites] {filename}',
            uploaded_by_id=current_user.id,
            total_records=total_records,
            users_added=sites_added,
            users_updated=sites_updated,
            status='error',
            error_message=str(e)
        ))
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        flash('Sites import failed: file encoding not supported. Please save the CSV as UTF-8.', 'danger')

    except ValueError as e:
        db.session.rollback()
        db.session.add(BulkUploadLog(
            filename=f'[Sites] {filename}',
            uploaded_by_id=current_user.id,
            total_records=total_records,
            users_added=sites_added,
            users_updated=sites_updated,
            status='error',
            error_message=str(e)
        ))
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
        flash(f'Sites import failed: {e}', 'danger')

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Bulk upload sites unexpected error: {e}', exc_info=True)
        flash('An unexpected error occurred during the sites import.', 'danger')

    return redirect(url_for('routes.upload_users') + '?tab=sites')
