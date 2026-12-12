"""
Attachment storage (private, unguessable names) and single-process scheduler tests.
"""
import io
import os
import types
import logging

import pytest

PDF_BYTES = b'%PDF-1.4\n%test\n'


def _seed_title(app):
    with app.app_context():
        from application.models import Title
        from main import db
        title = Title.query.first()
        if title is None:
            title = Title(title_name='Hardware Issue')
            db.session.add(title)
            db.session.commit()
        return title.id


class TestAttachmentStorage:
    def test_attachments_not_stored_under_static(self, app):
        static = os.path.abspath(app.static_folder)
        storage = os.path.abspath(app.config['UPLOAD_ATTACHMENT'])
        assert os.path.commonpath([static, storage]) != static

    def test_upload_saved_privately_with_random_name(self, app, user_client, tmp_path, monkeypatch):
        monkeypatch.setitem(app.config, 'UPLOAD_ATTACHMENT', str(tmp_path))
        title_id = _seed_title(app)

        r = user_client.post('/add_ticket', data={
            'title_id': str(title_id),
            'content': 'Printer jammed, see attached.',
            'attachment': (io.BytesIO(PDF_BYTES), 'scan.pdf'),
        }, content_type='multipart/form-data', follow_redirects=True)
        assert r.status_code == 200

        with app.app_context():
            from application.models import Ticket_attachment
            att = Ticket_attachment.query.order_by(Ticket_attachment.id.desc()).first()
            assert att is not None
            name = att.attach_image
            att_id = att.id

        assert os.path.isfile(tmp_path / name)
        # ticket_<id>_<32 hex chars>.pdf — no timestamp to guess
        random_part = name.rsplit('.', 1)[0].split('_')[-1]
        assert len(random_part) == 32 and int(random_part, 16) >= 0

        # Not reachable through the public static route ...
        assert user_client.get(f'/static/uploads/attachments/{name}').status_code == 404
        # ... only through the access-checked download route.
        r = user_client.get(f'/download_attachment/{att_id}')
        assert r.status_code == 200
        assert r.data == PDF_BYTES

    def test_legacy_attachments_are_moved(self, tmp_path):
        from main import _move_legacy_attachments
        legacy = tmp_path / 'application' / 'static' / 'uploads' / 'attachments'
        legacy.mkdir(parents=True)
        (legacy / 'ticket_1_20250101-120000.pdf').write_bytes(PDF_BYTES)
        target = tmp_path / 'private'
        target.mkdir()

        fake_app = types.SimpleNamespace(
            root_path=str(tmp_path),
            config={'UPLOAD_ATTACHMENT': str(target)},
            logger=logging.getLogger('test'),
        )
        _move_legacy_attachments(fake_app)

        assert (target / 'ticket_1_20250101-120000.pdf').read_bytes() == PDF_BYTES
        assert not legacy.exists()


class TestSchedulerLock:
    def test_only_one_process_gets_the_lock(self, tmp_path, monkeypatch):
        pytest.importorskip('fcntl')
        import main
        fake_app = types.SimpleNamespace(instance_path=str(tmp_path), logger=logging.getLogger('test'))

        monkeypatch.setattr(main, '_scheduler_lock_file', None)
        assert main._acquire_scheduler_lock(fake_app) is True
        first = main._scheduler_lock_file

        try:
            # Simulate a second worker: same lock file, no lock held in "its" globals.
            monkeypatch.setattr(main, '_scheduler_lock_file', None)
            assert main._acquire_scheduler_lock(fake_app) is False
            assert main.owns_scheduler() is False
        finally:
            first.close()

    def test_sync_is_noop_in_non_owner_process(self, app, monkeypatch):
        import main
        monkeypatch.setattr(main, '_scheduler_lock_file', None)
        calls = []
        monkeypatch.setattr(main.scheduler, 'add_job', lambda *a, **k: calls.append(k))
        monkeypatch.setattr(main.scheduler, 'remove_job', lambda *a, **k: calls.append(a))
        with app.app_context():
            main.sync_org_ftp_schedule()
        assert calls == []
