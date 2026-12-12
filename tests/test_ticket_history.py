"""
Ticket history: an append-only record of who changed what on a ticket, and when.

One logged-in client per test (see the note in test_priority_sla.py).
"""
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


def _create_ticket(app, client, **extra):
    data = {'title_id': str(_title_id(app)), 'initial_comment': 'Smartboard frozen.'}
    data.update(extra)
    client.post('/add_ticket', data=data, follow_redirects=True)
    with app.app_context():
        from application.models import Ticket
        return Ticket.query.order_by(Ticket.id.desc()).first().id


def _edit(app, client, ticket_id, **changes):
    with app.app_context():
        from application.models import Ticket
        from main import db
        t = db.session.get(Ticket, ticket_id)
        data = {'title_id': str(t.title_id), 'tck_status': t.tck_status}
    data.update(changes)
    return client.post(f'/edit_ticket/{ticket_id}', data=data, follow_redirects=True)


def _history(app, ticket_id):
    with app.app_context():
        from application.models import TicketHistory
        rows = (TicketHistory.query.filter_by(ticket_id=ticket_id)
                .order_by(TicketHistory.created_at, TicketHistory.id).all())
        return [(h.event, h.old_value, h.new_value, h.actor_name) for h in rows]


@pytest.fixture()
def specialist(app):
    """A Specialist user (assignable to tickets); removed afterwards."""
    from application.models import User
    from main import db
    with app.app_context():
        u = User(first_name='Sam', last_name='Tech', password='x', role_id=2, site_id=1,
                 status='Active', must_change_password=False)
        u.email = 'sam.tech@test.com'
        db.session.add(u)
        db.session.commit()
        uid = u.id
    yield uid
    with app.app_context():
        from application.models import Ticket
        Ticket.query.filter_by(assigned_to_id=uid).update({Ticket.assigned_to_id: None})
        db.session.delete(db.session.get(User, uid))
        db.session.commit()


def test_creating_a_ticket_is_recorded(app, admin_client):
    ticket_id = _create_ticket(app, admin_client, priority='urgent')
    assert _history(app, ticket_id) == [('created', None, 'Pending, Urgent priority', 'Admin User')]


def test_status_change_records_who_and_old_and_new(app, admin_client):
    ticket_id = _create_ticket(app, admin_client)
    _edit(app, admin_client, ticket_id, tck_status='2-progress')
    assert _history(app, ticket_id)[-1] == ('status', 'Pending', 'In Progress', 'Admin User')


def test_assignee_change_is_recorded(app, admin_client, specialist):
    ticket_id = _create_ticket(app, admin_client)
    _edit(app, admin_client, ticket_id, assigned_to_id=str(specialist))
    assert _history(app, ticket_id)[-1] == ('assignee', 'Unassigned', 'Sam Tech', 'Admin User')


def test_priority_escalation_and_category_changes_are_recorded(app, admin_client):
    ticket_id = _create_ticket(app, admin_client)
    other_title = _title_id(app, 'Network Down')
    _edit(app, admin_client, ticket_id, priority='low', escalate='1', title_id=str(other_title))
    events = {e[0]: e[1:3] for e in _history(app, ticket_id)[1:]}
    assert events == {
        'priority': ('Normal', 'Low'),
        'escalation': ('Not escalated', 'Escalated'),
        'category': ('Hardware Issue', 'Network Down'),
    }


def test_saving_without_changes_records_nothing(app, admin_client):
    ticket_id = _create_ticket(app, admin_client)
    r = _edit(app, admin_client, ticket_id)
    assert _history(app, ticket_id) == [('created', None, 'Pending, Normal priority', 'Admin User')]
    assert 'No changes detected' in r.get_data(as_text=True)


def test_requester_status_change_is_attributed_to_them(app, user_client):
    ticket_id = _create_ticket(app, user_client)
    _edit(app, user_client, ticket_id, tck_status='3-completed')
    assert _history(app, ticket_id)[-1] == ('status', 'Pending', 'Completed', 'Regular User')


def test_history_survives_ticket_deletion(app, admin_client):
    ticket_id = _create_ticket(app, admin_client)
    admin_client.post(f'/delete_ticket/{ticket_id}', follow_redirects=True)
    with app.app_context():
        from application.models import Ticket
        from main import db
        assert db.session.get(Ticket, ticket_id) is None
    history = _history(app, ticket_id)
    assert [h[0] for h in history] == ['created', 'deleted']
    assert history[-1][3] == 'Admin User'


def test_history_is_shown_on_the_ticket_page(app, admin_client, monkeypatch):
    ticket_id = _create_ticket(app, admin_client)
    _edit(app, admin_client, ticket_id, tck_status='2-progress')
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)  # template renders csrf_token
    html = admin_client.get(f'/edit_ticket/{ticket_id}').get_data(as_text=True)
    assert 'id="tickethistory"' in html
    assert 'Created the ticket' in html
    assert 'In Progress' in html and 'Admin User' in html
