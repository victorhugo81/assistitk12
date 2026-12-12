"""
Ticket priority (urgent / normal / low), SLA due times, and the overdue flag.

Each test uses a single logged-in client: pytest-flask keeps one app context
open per test, and Flask-Login caches the current user on `g`, so a second
client in the same test would still act as the first user.
"""
from datetime import datetime, timedelta, timezone

import pytest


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
    """Create a ticket through the form; return the new ticket's id."""
    data = {'title_id': str(_title_id(app)), 'initial_comment': 'Projector is dead.'}
    data.update(extra)
    with app.app_context():
        from application.models import Ticket
        before = Ticket.query.count()
    client.post('/add_ticket', data=data, follow_redirects=True)
    with app.app_context():
        from application.models import Ticket
        if Ticket.query.count() == before:
            return None
        return Ticket.query.order_by(Ticket.id.desc()).first().id


def _get(app, ticket_id):
    from application.models import Ticket
    from main import db
    return db.session.get(Ticket, ticket_id)


def _hours_until_due(ticket):
    return (ticket.due_at - ticket.created_at.replace(tzinfo=None)) / timedelta(hours=1)


def _set(app, ticket_id, **fields):
    with app.app_context():
        from main import db
        t = _get(app, ticket_id)
        for k, v in fields.items():
            setattr(t, k, v)
        db.session.commit()


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture()
def sla_hours(app):
    """Set custom SLA hours on the organization; restored to defaults afterwards."""
    def setter(urgent=None, normal=None, low=None):
        with app.app_context():
            from application.models import Organization
            from main import db
            org = db.session.get(Organization, 1)
            org.sla_urgent_hours, org.sla_normal_hours, org.sla_low_hours = urgent, normal, low
            db.session.commit()
    yield setter
    setter()


class TestCreate:
    def test_requester_can_choose_priority(self, app, user_client):
        ticket_id = _create_ticket(app, user_client, priority='urgent')
        with app.app_context():
            t = _get(app, ticket_id)
            assert t.priority == 'urgent'
            assert _hours_until_due(t) == pytest.approx(4)   # default Urgent SLA

    def test_priority_defaults_to_normal(self, app, user_client):
        ticket_id = _create_ticket(app, user_client)
        with app.app_context():
            t = _get(app, ticket_id)
            assert t.priority == 'normal'
            assert _hours_until_due(t) == pytest.approx(72)

    def test_unknown_priority_is_rejected(self, app, user_client):
        assert _create_ticket(app, user_client, priority='critical') is None

    def test_configured_sla_hours_are_used(self, app, user_client, sla_hours):
        sla_hours(urgent=2, normal=24, low=48)
        ticket_id = _create_ticket(app, user_client, priority='low')
        with app.app_context():
            assert _hours_until_due(_get(app, ticket_id)) == pytest.approx(48)


class TestChangePriority:
    def _edit(self, app, client, ticket_id, **extra):
        with app.app_context():
            t = _get(app, ticket_id)
            data = {'title_id': str(t.title_id), 'tck_status': t.tck_status}
        data.update(extra)
        return client.post(f'/edit_ticket/{ticket_id}', data=data, follow_redirects=True)

    def test_staff_change_resets_due_time(self, app, admin_client):
        ticket_id = _create_ticket(app, admin_client, priority='low')
        r = self._edit(app, admin_client, ticket_id, priority='urgent')
        assert r.status_code == 200
        with app.app_context():
            t = _get(app, ticket_id)
            assert t.priority == 'urgent'
            assert _hours_until_due(t) == pytest.approx(4)   # from created_at, not from now

    def test_requester_cannot_change_priority_after_creating(self, app, user_client):
        ticket_id = _create_ticket(app, user_client, priority='normal')
        self._edit(app, user_client, ticket_id, priority='urgent')
        with app.app_context():
            assert _get(app, ticket_id).priority == 'normal'


class TestOverdue:
    def test_open_ticket_past_due_is_overdue(self, app, user_client):
        ticket_id = _create_ticket(app, user_client)
        _set(app, ticket_id, due_at=_utcnow() - timedelta(minutes=1))
        with app.app_context():
            from application.models import Ticket
            t = _get(app, ticket_id)
            assert t.is_overdue
            assert Ticket.query.filter(Ticket.overdue_clause(), Ticket.id == ticket_id).count() == 1

    def test_completed_ticket_is_never_overdue(self, app, user_client):
        ticket_id = _create_ticket(app, user_client)
        _set(app, ticket_id, due_at=_utcnow() - timedelta(days=5), tck_status='3-completed')
        with app.app_context():
            from application.models import Ticket
            assert not _get(app, ticket_id).is_overdue
            assert Ticket.query.filter(Ticket.overdue_clause(), Ticket.id == ticket_id).count() == 0

    def test_not_yet_due_is_not_overdue(self, app, user_client):
        ticket_id = _create_ticket(app, user_client)
        with app.app_context():
            assert not _get(app, ticket_id).is_overdue

    def test_overdue_filter_and_badge_in_ticket_list(self, app, admin_client):
        late = _create_ticket(app, admin_client, initial_comment='LATE-TICKET')
        _create_ticket(app, admin_client, initial_comment='ON-TIME-TICKET')
        _set(app, late, due_at=_utcnow() - timedelta(hours=1))
        html = admin_client.get('/tickets?status_filter=overdue&per_page=50').get_data(as_text=True)
        assert 'LATE-TICKET' in html
        assert 'ON-TIME-TICKET' not in html
        assert 'overdue-badge' in html

    def test_dashboard_shows_overdue_count(self, app, admin_client):
        late = _create_ticket(app, admin_client)
        _set(app, late, due_at=_utcnow() - timedelta(hours=1))
        html = admin_client.get('/').get_data(as_text=True)
        assert 'overdue.' in html and 'status_filter=overdue' in html


class TestListOrder:
    def test_open_tickets_sorted_by_priority(self, app, admin_client):
        # Complete everything else so only these three are open.
        with app.app_context():
            from application.models import Ticket
            from main import db
            Ticket.query.update({Ticket.tck_status: '3-completed', Ticket.escalated: 0})
            db.session.commit()
        for priority in ('low', 'urgent', 'normal'):
            _create_ticket(app, admin_client, priority=priority, initial_comment=f'SORT-{priority}')
        html = admin_client.get('/tickets?per_page=50').get_data(as_text=True)
        positions = [html.index(f'SORT-{p}') for p in ('urgent', 'normal', 'low')]
        assert positions == sorted(positions)


class TestSLAConfig:
    def test_admin_can_set_sla_hours(self, app, admin_client, sla_hours):
        r = admin_client.post('/sla-config', data={'sla_urgent_hours': '8', 'sla_normal_hours': '48',
                                                   'sla_low_hours': '120'})
        assert r.status_code == 302
        with app.app_context():
            from application.models import Organization
            from main import db
            org = db.session.get(Organization, 1)
            assert (org.sla_urgent_hours, org.sla_normal_hours, org.sla_low_hours) == (8, 48, 120)

    def test_invalid_hours_rejected(self, app, admin_client, sla_hours):
        admin_client.post('/sla-config', data={'sla_urgent_hours': '0', 'sla_normal_hours': '48',
                                               'sla_low_hours': '120'})
        with app.app_context():
            from application.models import Organization
            from main import db
            assert db.session.get(Organization, 1).sla_urgent_hours is None

    def test_non_admin_cannot_set_sla(self, app, user_client, sla_hours):
        r = user_client.post('/sla-config', data={'sla_urgent_hours': '1', 'sla_normal_hours': '1',
                                                  'sla_low_hours': '1'})
        assert r.status_code == 403

    def test_settings_page_shows_effective_hours(self, app, admin_client, monkeypatch):
        monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)  # template renders csrf_token
        html = admin_client.get('/organization').get_data(as_text=True)
        assert 'id="sla-config"' in html
        assert 'value="72"' in html
