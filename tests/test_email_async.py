"""
Notification emails are sent in the background so slow SMTP can't block a request.
"""
import threading
import time

import pytest


class FakeConnection:
    """Stands in for a Flask-Mail SMTP connection."""

    def __init__(self, delay=0.0, fail=False):
        self.delay, self.fail = delay, fail
        self.sent, self.threads = [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send(self, msg):
        time.sleep(self.delay)
        self.threads.append(threading.current_thread().name)
        if self.fail:
            raise ConnectionError('SMTP down')
        self.sent.append(msg)


@pytest.fixture()
def fake_smtp(app, monkeypatch):
    from application import email_utils
    monkeypatch.setattr(email_utils, '_is_mail_configured', lambda: True)

    def install(**kwargs):
        conn = FakeConnection(**kwargs)
        monkeypatch.setattr(email_utils.mail, 'connect', lambda: conn)
        return conn
    return install


@pytest.fixture()
def ticket(app):
    """A ticket created by the teacher and assigned to the admin."""
    from main import db
    from application.models import Ticket, Title, User, Site
    from application.utils import hash_email
    with app.app_context():
        key = app.config['SECRET_KEY']
        teacher = User.query.filter_by(email_hash=hash_email('user@test.com', key)).first()
        admin = User.query.filter_by(email_hash=hash_email('admin@test.com', key)).first()
        title = Title.query.first() or Title(title_name='Hardware Issue')
        db.session.add(title)
        db.session.flush()
        t = Ticket(title_id=title.id, tck_status='1-pending', user_id=teacher.id,
                   site_id=Site.query.first().id, assigned_to_id=admin.id)
        db.session.add(t)
        db.session.commit()
        yield t
        db.session.delete(t)
        db.session.commit()


def test_notification_does_not_block_the_caller(app, fake_smtp, ticket):
    from application.email_utils import send_ticket_notification
    conn = fake_smtp(delay=0.5)
    with app.test_request_context():
        start = time.monotonic()
        future = send_ticket_notification('status', ticket, old_status='1-pending', new_status='2-progress')
        assert time.monotonic() - start < 0.2   # returned before SMTP finished
    future.result(timeout=5)
    assert len(conn.sent) == 1
    assert conn.sent[0].recipients == ['user@test.com']
    assert conn.threads[0].startswith('mail')   # sent from the mail pool, not the request thread


def test_comment_notifies_both_parties_except_commenter(app, fake_smtp, ticket):
    from application.email_utils import send_ticket_notification
    from application.models import User
    from main import db
    conn = fake_smtp()
    with app.test_request_context():
        outsider = db.session.get(User, ticket.user_id)  # the creator comments ...
        send_ticket_notification('comment', ticket, commenter=outsider, comment_text='hi').result(timeout=5)
    # ... so only the assignee is emailed.
    assert [m.recipients for m in conn.sent] == [['admin@test.com']]


def test_smtp_failure_is_logged_not_raised(app, fake_smtp, ticket, caplog):
    from application.email_utils import send_ticket_notification
    fake_smtp(fail=True)
    with app.test_request_context():
        future = send_ticket_notification('assigned', ticket, new_assignee=ticket.assigned_to)
    future.result(timeout=5)   # the background job itself must not raise
    assert 'SMTP down' in caplog.text


def test_nothing_sent_when_mail_not_configured(app, ticket):
    from application.email_utils import send_ticket_notification
    with app.test_request_context():
        assert send_ticket_notification('status', ticket, old_status='1-pending', new_status='2-progress') is None
