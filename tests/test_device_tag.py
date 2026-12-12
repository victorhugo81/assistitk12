"""
Device asset tag / serial number on tickets.

One logged-in client per test (see the note in test_priority_sla.py).
"""
from datetime import datetime, timezone

import pytest

from application.utils import normalize_device_tag


class TestNormalize:
    @pytest.mark.parametrize('raw, expected', [
        ('  5cd1234xyz ', '5CD1234XYZ'),
        ('HS-01234', 'HS-01234'),
        ('cb/2024.07_a', 'CB/2024.07_A'),
        ('', None),
        ('   ', None),
        (None, None),
    ])
    def test_cleans_up_values(self, raw, expected):
        assert normalize_device_tag(raw) == expected

    @pytest.mark.parametrize('raw', ['5CD 1234', 'tag<script>', '-LEADING', 'A' * 65])
    def test_rejects_invalid_values(self, raw):
        with pytest.raises(ValueError):
            normalize_device_tag(raw)


def _title_id(app):
    with app.app_context():
        from application.models import Title
        from main import db
        title = Title.query.first()
        if title is None:
            title = Title(title_name='Hardware Issue')
            db.session.add(title)
            db.session.commit()
        return title.id


def _create_ticket(app, client, **extra):
    data = {'title_id': str(_title_id(app)), 'initial_comment': 'Screen cracked.'}
    data.update(extra)
    with app.app_context():
        from application.models import Ticket
        before = Ticket.query.count()
    r = client.post('/add_ticket', data=data, follow_redirects=True)
    with app.app_context():
        from application.models import Ticket
        if Ticket.query.count() == before:
            return None, r
        return Ticket.query.order_by(Ticket.id.desc()).first().id, r


def _ticket(app, ticket_id):
    from application.models import Ticket
    from main import db
    with app.app_context():
        t = db.session.get(Ticket, ticket_id)
        return {'device_tag': t.device_tag, 'title_id': t.title_id, 'tck_status': t.tck_status}


def test_device_is_saved_normalized(app, user_client):
    ticket_id, _ = _create_ticket(app, user_client, device_tag=' 5cd1234xyz ')
    assert _ticket(app, ticket_id)['device_tag'] == '5CD1234XYZ'


def test_device_is_optional(app, user_client):
    ticket_id, _ = _create_ticket(app, user_client)
    assert _ticket(app, ticket_id)['device_tag'] is None


def test_invalid_device_is_rejected_with_message(app, user_client, monkeypatch):
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', False)
    ticket_id, r = _create_ticket(app, user_client, device_tag='5CD 1234')
    assert ticket_id is None
    assert 'Device ID can only contain' in r.get_data(as_text=True)


def test_device_change_is_saved_and_recorded_in_history(app, user_client):
    ticket_id, _ = _create_ticket(app, user_client, device_tag='OLD-1')
    t = _ticket(app, ticket_id)
    user_client.post(f'/edit_ticket/{ticket_id}', data={
        'title_id': str(t['title_id']), 'tck_status': t['tck_status'], 'device_tag': 'new-2'})
    assert _ticket(app, ticket_id)['device_tag'] == 'NEW-2'
    with app.app_context():
        from application.models import TicketHistory
        last = TicketHistory.query.filter_by(ticket_id=ticket_id).order_by(TicketHistory.id.desc()).first()
        assert (last.event, last.old_value, last.new_value) == ('device', 'OLD-1', 'NEW-2')


def test_ticket_list_filters_by_device(app, admin_client):
    _create_ticket(app, admin_client, device_tag='FILTER-A', initial_comment='FIRST-DEVICE')
    _create_ticket(app, admin_client, device_tag='FILTER-B', initial_comment='SECOND-DEVICE')
    html = admin_client.get('/tickets?device_filter=filter-a&per_page=50').get_data(as_text=True)
    assert 'FIRST-DEVICE' in html
    assert 'SECOND-DEVICE' not in html


def _add_ticket_directly(app, owner_email, device_tag):
    """Create a ticket in the DB for another user (avoids a second client in the test)."""
    from application.models import Ticket, User
    from application.utils import hash_email
    from main import db
    with app.app_context():
        owner = User.query.filter_by(email_hash=hash_email(owner_email, app.config['SECRET_KEY'])).first()
        t = Ticket(title_id=_title_id(app), tck_status='1-pending', user_id=owner.id, site_id=owner.site_id,
                   escalated=0, priority='normal', device_tag=device_tag,
                   created_at=datetime.now(timezone.utc))
        t.apply_sla()
        db.session.add(t)
        db.session.commit()
        return t.id


def test_staff_see_other_tickets_for_the_same_device(app, admin_client, monkeypatch):
    _add_ticket_directly(app, 'user@test.com', 'SHARED-DEV')
    ticket_id, _ = _create_ticket(app, admin_client, device_tag='SHARED-DEV')
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)  # template renders csrf_token
    html = admin_client.get(f'/edit_ticket/{ticket_id}').get_data(as_text=True)
    assert 'other ticket' in html and 'device_filter=SHARED-DEV' in html


def test_other_ticket_count_only_includes_tickets_the_user_can_see(app, user_client, monkeypatch):
    # The admin's ticket for the same device must not be counted for the teacher.
    _add_ticket_directly(app, 'admin@test.com', 'PRIVATE-DEV')
    ticket_id, _ = _create_ticket(app, user_client, device_tag='PRIVATE-DEV')
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    html = user_client.get(f'/edit_ticket/{ticket_id}').get_data(as_text=True)
    assert 'PRIVATE-DEV' in html
    assert 'other ticket' not in html


def test_notification_email_includes_device(app, user_client, monkeypatch):
    from application import email_utils
    sent = []
    monkeypatch.setattr(email_utils, '_is_mail_configured', lambda: True)
    monkeypatch.setattr(email_utils, '_send_in_background', lambda emails, desc: sent.extend(emails))
    ticket_id = _add_ticket_directly(app, 'user@test.com', 'MAIL-DEV')
    with app.test_request_context():
        from application.models import Ticket, User
        from main import db
        t = db.session.get(Ticket, ticket_id)
        email_utils.send_ticket_notification('assigned', t, new_assignee=db.session.get(User, t.user_id))
    assert 'Device: MAIL-DEV' in sent[0]['body']
