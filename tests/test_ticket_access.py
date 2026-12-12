"""
Ticket access rules that must agree everywhere: the ticket list, the CSV export,
the "other tickets for this device" count, ticket pages and the dashboard all
scope Technicians by the ticket's site (Ticket.site_id), and only staff who can
see the "Assigned to" control may change a ticket's assignee.

One logged-in client per test (see the note in test_priority_sla.py).
"""
from datetime import datetime, timezone

import pytest


def _login(app, user_id):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['_user_id'] = str(user_id)
        sess['_fresh'] = True
    return c


@pytest.fixture()
def two_sites(app):
    """A second site, a Technician at each site, a Specialist, and a teacher who moved
    from site 1 to site 2 after filing a ticket at site 1. Removed afterwards."""
    from application.models import Site, User, Ticket, Title
    from main import db
    with app.app_context():
        site2 = Site(site_name='Second School', site_acronyms='SS', site_cds='2', site_code='2',
                     site_address='2 Main St', site_type='School')
        db.session.add(site2)
        db.session.flush()

        def user(first, role_id, site_id, email):
            u = User(first_name=first, last_name='Test', password='x', role_id=role_id, site_id=site_id,
                     status='Active', must_change_password=False)
            u.email = email
            db.session.add(u)
            return u

        tech1 = user('TechOne', 3, 1, 'tech1@test.com')
        tech2 = user('TechTwo', 3, site2.id, 'tech2@test.com')
        specialist = user('Spec', 2, 1, 'spec@test.com')
        mover = user('Mover', 4, 1, 'mover@test.com')
        db.session.flush()

        title = Title.query.first() or Title(title_name='Hardware Issue')
        db.session.add(title)
        db.session.flush()
        ticket = Ticket(title_id=title.id, tck_status='1-pending', user_id=mover.id, site_id=1, escalated=0,
                        priority='normal', device_tag='MOVED-DEV', created_at=datetime.now(timezone.utc))
        ticket.apply_sla()
        db.session.add(ticket)
        db.session.flush()
        mover.site_id = site2.id  # the teacher changes schools after filing the ticket
        db.session.commit()
        ids = dict(site2=site2.id, tech1=tech1.id, tech2=tech2.id, specialist=specialist.id,
                   mover=mover.id, ticket=ticket.id)
    yield ids
    with app.app_context():
        from application.models import TicketHistory
        TicketHistory.query.filter_by(ticket_id=ids['ticket']).delete()
        db.session.delete(db.session.get(Ticket, ids['ticket']))
        for key in ('tech1', 'tech2', 'specialist', 'mover'):
            db.session.delete(db.session.get(User, ids[key]))
        db.session.delete(db.session.get(Site, ids['site2']))
        db.session.commit()


def _table(html):
    return html[html.index('<tbody>'):html.index('</tbody>')]


def test_technician_at_the_tickets_site_sees_it_in_list_and_export(app, two_sites):
    c = _login(app, two_sites['tech1'])
    t = two_sites['ticket']
    assert c.get(f'/edit_ticket/{t}').status_code == 200
    assert f'/edit_ticket/{t}"' in _table(c.get('/tickets?per_page=50').get_data(as_text=True))
    assert f'\n{t},' in c.get('/tickets/export.csv').get_data(as_text=True)


def test_technician_at_another_site_cannot_see_it_anywhere(app, two_sites):
    c = _login(app, two_sites['tech2'])
    t = two_sites['ticket']
    assert c.get(f'/edit_ticket/{t}', follow_redirects=False).status_code == 302  # "no permission" redirect
    assert f'/edit_ticket/{t}"' not in _table(c.get('/tickets?per_page=50').get_data(as_text=True))
    assert f'\n{t},' not in c.get('/tickets/export.csv').get_data(as_text=True)
    assert f'\n{t},' not in c.get(f'/tickets/export.csv?device_filter=MOVED-DEV').get_data(as_text=True)


def test_requester_still_sees_their_ticket_after_changing_schools(app, two_sites):
    c = _login(app, two_sites['mover'])
    t = two_sites['ticket']
    assert c.get(f'/edit_ticket/{t}').status_code == 200
    assert f'/edit_ticket/{t}"' in _table(c.get('/tickets?per_page=50').get_data(as_text=True))


def _post_edit(app, client, ticket_id, **extra):
    from application.models import Ticket
    from main import db
    with app.app_context():
        t = db.session.get(Ticket, ticket_id)
        data = {'title_id': str(t.title_id), 'tck_status': t.tck_status}
    data.update(extra)
    client.post(f'/edit_ticket/{ticket_id}', data=data)
    with app.app_context():
        return db.session.get(Ticket, ticket_id).assigned_to_id


@pytest.mark.parametrize('who', ['mover', 'tech1'])
def test_only_admin_and_specialist_can_reassign(app, two_sites, who):
    c = _login(app, two_sites[who])
    assert _post_edit(app, c, two_sites['ticket'], assigned_to_id=str(two_sites['specialist'])) is None


def test_specialist_can_reassign(app, two_sites):
    c = _login(app, two_sites['specialist'])
    assert _post_edit(app, c, two_sites['ticket'], assigned_to_id=str(two_sites['tech1'])) == two_sites['tech1']
