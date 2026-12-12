"""
CSV export of the (filtered) ticket list, and the list's date-range filter.

One logged-in client per test (see the note in test_priority_sla.py).
"""
import csv
import glob
import io
import os
import re
from datetime import datetime

import pytest


def _title_id(app, name='Hardware Issue'):
    with app.app_context():
        from application.models import Title
        from main import db
        title = Title.query.filter_by(title_name=name).first()
        if title is None:
            title = Title(title_name=name)
            db.session.add(title)
            db.session.commit()
        return title.id


def _add_ticket(app, owner_email='admin@test.com', title='Hardware Issue', **fields):
    """Insert a ticket directly (fast, and lets tests control created_at)."""
    from application.models import Ticket, User
    from application.utils import hash_email
    from main import db
    title_id = _title_id(app, title)
    with app.app_context():
        owner = User.query.filter_by(email_hash=hash_email(owner_email, app.config['SECRET_KEY'])).first()
        values = dict(title_id=title_id, tck_status='1-pending', user_id=owner.id, site_id=owner.site_id,
                      escalated=0, priority='normal', created_at=datetime(2026, 3, 10, 15, 0))
        values.update(fields)
        t = Ticket(**values)
        t.apply_sla()
        db.session.add(t)
        db.session.commit()
        return t.id


def _export(client, query=''):
    r = client.get('/tickets/export.csv' + query)
    assert r.status_code == 200, r.status_code
    text = r.get_data(as_text=True)
    assert text.startswith('﻿')  # BOM so Excel reads UTF-8
    rows = list(csv.reader(io.StringIO(text[1:])))
    return r, rows[0], {row[0]: dict(zip(rows[0], row)) for row in rows[1:]}


def test_export_is_a_csv_download_with_expected_columns(app, admin_client):
    ticket_id = _add_ticket(app, device_tag='EXP-1', priority='urgent')
    r, header, rows = _export(admin_client)
    assert r.mimetype == 'text/csv'
    assert r.headers['Content-Disposition'].startswith('attachment; filename="tickets-')
    assert header == ['Ticket #', 'Created', 'Category', 'Site', 'Requester', 'Assigned To', 'Status',
                      'Priority', 'Escalated', 'Overdue', 'Due', 'Completed', 'Last Updated', 'Device']
    row = rows[str(ticket_id)]
    assert (row['Priority'], row['Device'], row['Status'], row['Requester']) == \
        ('Urgent', 'EXP-1', 'Pending', 'Admin User')


def test_export_applies_the_same_filters_as_the_list(app, admin_client):
    wanted = _add_ticket(app, priority='low', device_tag='FILTERED-DEV')
    other = _add_ticket(app, priority='low', device_tag='OTHER-DEV')
    _, _, rows = _export(admin_client, '?priority_filter=low&device_filter=filtered-dev')
    assert str(wanted) in rows and str(other) not in rows


def test_created_date_range_filter(app, admin_client):
    inside = _add_ticket(app, created_at=datetime(2025, 1, 15, 12, 0), device_tag='RANGE-IN')
    outside = _add_ticket(app, created_at=datetime(2025, 2, 15, 12, 0), device_tag='RANGE-OUT')
    _, _, rows = _export(admin_client, '?created_from=2025-01-01&created_to=2025-01-31')
    assert str(inside) in rows and str(outside) not in rows
    # The list page uses the same filter
    html = admin_client.get('/tickets?created_from=2025-01-01&created_to=2025-01-31&per_page=50').get_data(as_text=True)
    table = html[html.index('<tbody>'):html.index('</tbody>')]  # the nav bell also links recent tickets
    assert f'/edit_ticket/{inside}"' in table and f'/edit_ticket/{outside}"' not in table


def test_invalid_dates_are_ignored(app, admin_client):
    ticket_id = _add_ticket(app)
    _, _, rows = _export(admin_client, '?created_from=not-a-date')
    assert str(ticket_id) in rows


def test_spreadsheet_formulas_are_neutralized(app, admin_client):
    ticket_id = _add_ticket(app, title='=HYPERLINK("http://evil.example","click")')
    _, _, rows = _export(admin_client)
    assert rows[str(ticket_id)]['Category'] == '\'=HYPERLINK("http://evil.example","click")'


def test_completed_time_comes_from_ticket_history(app, admin_client):
    ticket_id = _add_ticket(app)
    with app.app_context():
        from application.models import Ticket
        from main import db
        t = db.session.get(Ticket, ticket_id)
        data = {'title_id': str(t.title_id), 'tck_status': '3-completed'}
    admin_client.post(f'/edit_ticket/{ticket_id}', data=data)
    _, _, rows = _export(admin_client)
    assert rows[str(ticket_id)]['Status'] == 'Completed'
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}', rows[str(ticket_id)]['Completed'])


def test_teachers_cannot_export(app, user_client):
    assert user_client.get('/tickets/export.csv').status_code == 403


def test_export_link_carries_the_active_filters(app, admin_client, monkeypatch):
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)  # base template renders csrf_token
    html = admin_client.get('/tickets?priority_filter=urgent&created_from=2026-01-01&page=2').get_data(as_text=True)
    link = re.search(r'href="(/tickets/export\.csv[^"]*)"', html).group(1).replace('&amp;', '&')
    assert 'priority_filter=urgent' in link and 'created_from=2026-01-01' in link
    assert 'page=' not in link
    assert 'Clear Filters' in html


def test_teachers_do_not_see_the_export_button(app, user_client, monkeypatch):
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    html = user_client.get('/tickets').get_data(as_text=True)
    assert '/tickets/export.csv' not in html


def test_no_inline_event_handlers_in_templates():
    """Inline on*="..." handlers are blocked by our CSP; use nonce'd scripts instead.

    Remaining known offenders are listed here until they're converted.
    """
    known = {'bulk_upload_data.html', 'change_password.html', 'edit_notification.html'}
    root = os.path.join(os.path.dirname(__file__), '..', 'application', 'templates')
    offenders = set()
    for path in glob.glob(os.path.join(root, '**', '*.html'), recursive=True):
        with open(path, encoding='utf-8') as f:
            if re.search(r'\son(change|click|submit|input|load)="', f.read()):
                offenders.add(os.path.basename(path))
    assert offenders <= known, f'New inline event handlers in: {sorted(offenders - known)}'
