import os
from flask import Flask, g, url_for
from flask_wtf.csrf import CSRFProtect
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_mail import Mail
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_apscheduler import APScheduler
from werkzeug.middleware.proxy_fix import ProxyFix
from config import config, ProductionConfig

# Initialize global extensions
db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
mail = Mail()
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["200 per hour", "50 per minute"],
)
scheduler = APScheduler()


@login_manager.user_loader
def load_user(user_id):
    from application.models import User
    return db.session.get(User, int(user_id))

def create_app(config_name=None):
    # Secure by default: if the caller doesn't specify a config, fall back to
    # FLASK_CONFIG (set FLASK_CONFIG=development in .env for local dev), and
    # only then to 'default' (ProductionConfig). This is what keeps
    # `gunicorn "main:create_app()"` — i.e. no explicit config argument —
    # from silently running in debug mode.
    config_name = config_name or os.environ.get('FLASK_CONFIG', 'default')
    app = Flask(
        __name__,
        template_folder='application/templates',
        static_folder='application/static'
    )

    # Use environment-specific configuration
    app.config.from_object(config[config_name])

    # Ticket attachments live OUTSIDE the static folder so the only way to
    # reach one is the download_attachment route, which enforces
    # can_access_ticket(). Anything under static/ is served to anyone,
    # unauthenticated and un-rate-limited. Override with ATTACHMENT_DIR.
    app.config.setdefault(
        'UPLOAD_ATTACHMENT',
        os.environ.get('ATTACHMENT_DIR') or os.path.join(app.instance_path, 'attachments'),
    )
    os.makedirs(app.config['UPLOAD_ATTACHMENT'], exist_ok=True)
    _move_legacy_attachments(app)

    # Production startup guards — catch misconfiguration before the app serves traffic.
    # Checked against the resolved config class (not the string key) so that
    # 'default' — which now also resolves to ProductionConfig — is guarded too.
    if config[config_name] is ProductionConfig:
        if app.config.get('SECRET_KEY') == 'dev-secret-key':
            raise RuntimeError(
                "SECRET_KEY must be set to a strong random value in production. "
                "Set the SECRET_KEY environment variable."
            )
        if app.config.get('RATELIMIT_STORAGE_URI', 'memory://') == 'memory://':
            raise RuntimeError(
                "RATELIMIT_STORAGE_URI must be set to a persistent backend "
                "(e.g. redis://localhost:6379/0) in production. "
                "In-memory storage resets on every restart, making rate limits ineffective."
            )

    # Trust one layer of reverse-proxy headers (Nginx/Apache sets X-Forwarded-For)
    # so rate limiting sees the real client IP instead of the proxy's IP.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    
    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)
    limiter.init_app(app)
    scheduler.init_app(app)
    login_manager.login_view = "routes.login"

    # Static assets (CSS/JS/images) shouldn't count against the default
    # per-IP rate limit — a single page view can request a dozen of them.
    @limiter.request_filter
    def _exempt_static():
        from flask import request as _request
        return _request.endpoint == 'static'

    # Warn if session cookies are not HTTPS-only outside of debug mode
    if not app.debug and not app.config.get('SESSION_COOKIE_SECURE'):
        import warnings
        warnings.warn(
            "SESSION_COOKIE_SECURE is False in a non-debug environment. "
            "Session cookies will be transmitted over HTTP.",
            RuntimeWarning,
            stacklevel=2,
        )

    # Warn if rate-limit storage is in-memory (ineffective across restarts)
    if app.config.get('RATELIMIT_STORAGE_URI', 'memory://') == 'memory://':
        import warnings
        warnings.warn(
            "Rate limiter is using in-memory storage. Counters reset on every restart. "
            "Set RATELIMIT_STORAGE_URI=redis://... for persistent rate limiting.",
            RuntimeWarning,
            stacklevel=2,
        )

    migrate = Migrate(app, db)

    # Jinja filter: convert UTC datetime to local system time
    from datetime import timezone as _tz
    def localtime(dt, fmt='%m-%d-%Y %H:%M'):
        if dt is None:
            return ''
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_tz.utc)
        return dt.astimezone().strftime(fmt)
    app.jinja_env.filters['localtime'] = localtime

    # Cache-busting for static assets: appends the file's mtime as ?v= so a
    # changed stylesheet/script is fetched immediately instead of served from
    # the browser cache (Flask sets no cache headers on static files).
    @app.template_global()
    def static_bust(filename):
        try:
            version = int(os.path.getmtime(os.path.join(app.static_folder, filename)))
        except OSError:
            version = 0
        return url_for('static', filename=filename, v=version)

    # Register blueprint
    from application.routes import routes_blueprint
    app.register_blueprint(routes_blueprint)

    # Per-request CSP nonce for inline <script> blocks — lets templates opt
    # in individually (nonce="{{ g.csp_nonce }}") instead of the CSP allowing
    # 'unsafe-inline' globally, which would let any injected <script> run too.
    import secrets as _secrets

    @app.before_request
    def set_csp_nonce():
        g.csp_nonce = _secrets.token_urlsafe(16)

    # Security headers applied to every response
    @app.after_request
    def set_security_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response.headers['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=()'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{g.get('csp_nonce', '')}'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "frame-ancestors 'self';"
        )
        # HSTS: only send over HTTPS — skip in debug mode to avoid breaking HTTP dev
        if not app.debug:
            response.headers['Strict-Transport-Security'] = (
                'max-age=31536000; includeSubDomains'
            )
        return response

    # Override Flask-Mail config with any settings stored in the database.
    # This ensures notifications use the admin-configured SMTP settings
    # on every startup, not just after the settings form is saved.
    with app.app_context():
        try:
            from application.models import Organization
            from application.utils import decrypt_mail_password
            org = db.session.get(Organization, 1)
            if org and org.mail_server:
                app.config['MAIL_SERVER'] = org.mail_server
                if org.mail_port:
                    app.config['MAIL_PORT'] = org.mail_port
                app.config['MAIL_USE_TLS'] = bool(org.mail_use_tls)
                app.config['MAIL_USE_SSL'] = bool(org.mail_use_ssl)
                app.config['MAIL_USERNAME'] = org.mail_username
                app.config['MAIL_PASSWORD'] = decrypt_mail_password(
                    org.mail_password or '', app.config['SECRET_KEY']
                )
                app.config['MAIL_DEFAULT_SENDER'] = org.mail_default_sender
                mail.init_app(app)
        except Exception:
            pass  # DB not ready on first run — env var defaults remain active

    # Only ONE process may run the scheduler. Under `gunicorn -w 4` every
    # worker calls create_app(); without this lock each would start its own
    # APScheduler and the FTP import would run 4 times concurrently.
    if not scheduler.running and _acquire_scheduler_lock(app):
        with app.app_context():
            sync_org_ftp_schedule()
        # Settings saved through another worker reach this process via the DB.
        scheduler.add_job(
            id='org_ftp_schedule_sync',
            func=_sync_org_ftp_schedule_job,
            trigger='interval',
            seconds=60,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()

    return app


# --------------------------------------------------------------------------
# Attachment storage
# --------------------------------------------------------------------------

def _move_legacy_attachments(app):
    """One-time move of attachments out of the old, publicly served
    static/uploads/attachments folder into UPLOAD_ATTACHMENT.

    Safe to run from several workers at once: a file another worker already
    moved is simply skipped.
    """
    import shutil
    legacy_dir = os.path.join(app.root_path, 'application', 'static', 'uploads', 'attachments')
    target_dir = app.config['UPLOAD_ATTACHMENT']
    if not os.path.isdir(legacy_dir) or os.path.abspath(legacy_dir) == os.path.abspath(target_dir):
        return
    for name in os.listdir(legacy_dir):
        src = os.path.join(legacy_dir, name)
        dst = os.path.join(target_dir, name)
        if not os.path.isfile(src):
            continue
        try:
            if os.path.exists(dst):
                app.logger.warning(f"Legacy attachment {name!r} already exists in {target_dir}; left in place.")
                continue
            shutil.move(src, dst)
            app.logger.info(f"Moved legacy attachment {name!r} to private storage.")
        except FileNotFoundError:
            pass  # another worker moved it first
        except OSError as e:
            app.logger.error(f"Could not move legacy attachment {name!r}: {e}")
    # Remove the now-empty public folders so nothing is left to serve.
    for d in (legacy_dir, os.path.dirname(legacy_dir)):
        try:
            os.rmdir(d)
        except OSError:
            break  # not empty or already gone


# --------------------------------------------------------------------------
# Scheduler (single-process)
# --------------------------------------------------------------------------

_scheduler_lock_file = None  # held open for the life of the owning process (True on Windows)
_UNSET = object()
_ftp_schedule_signature = _UNSET  # last FTP schedule applied in this process


def _acquire_scheduler_lock(app):
    """Return True if this process should run the scheduler.

    Uses a non-blocking exclusive flock on instance/scheduler.lock. The OS
    releases it when the owning process exits, so a replacement worker can
    take over. On platforms without fcntl (Windows) there is no multi-worker
    gunicorn, so the single process just runs the scheduler.
    """
    global _scheduler_lock_file
    if _scheduler_lock_file is not None:
        return True
    try:
        import fcntl
    except ImportError:
        _scheduler_lock_file = True
        return True
    os.makedirs(app.instance_path, exist_ok=True)
    lock_file = open(os.path.join(app.instance_path, 'scheduler.lock'), 'w')
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_file.close()
        app.logger.info("Scheduler already running in another process; not starting it here.")
        return False
    _scheduler_lock_file = lock_file
    app.logger.info(f"Scheduler started in process {os.getpid()}.")
    return True


def owns_scheduler():
    """True if the scheduler runs in this process."""
    return _scheduler_lock_file is not None


def sync_org_ftp_schedule():
    """Make the 'org_ftp_schedule' job match the Organization settings.

    Must be called inside an app context. Does nothing in a process that
    doesn't run the scheduler; that process's changes reach the scheduler
    owner through the database within a minute (see the sync job).
    The job is only re-added when the settings actually changed: replacing a
    cron job recomputes its next run from "now", which could skip a run
    that is due at that very moment.
    """
    global _ftp_schedule_signature
    if not owns_scheduler():
        return
    try:
        from application.models import Organization
        from application.scheduled_jobs import run_org_ftp_schedule
        org = db.session.get(Organization, 1)
        if org and org.ftp_schedule_enabled and org.ftp_schedule_hour is not None:
            signature = (org.ftp_schedule_days or '*', org.ftp_schedule_hour, org.ftp_schedule_minute or 0)
        else:
            signature = None

        if signature == _ftp_schedule_signature:
            return
        if signature:
            day_of_week, hour, minute = signature
            scheduler.add_job(
                id='org_ftp_schedule',
                func=run_org_ftp_schedule,
                trigger='cron',
                day_of_week=day_of_week,
                hour=hour,
                minute=minute,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
        else:
            try:
                scheduler.remove_job('org_ftp_schedule')
            except Exception:
                pass
        _ftp_schedule_signature = signature
    except Exception:
        pass  # DB not ready on first run


def _sync_org_ftp_schedule_job():
    with scheduler.app.app_context():
        sync_org_ftp_schedule()

if __name__ == "__main__":
    # Get environment from environment variable or use default
    env = os.environ.get('FLASK_ENV', 'development')
    app = create_app(env)

    app.run(debug=app.debug)

