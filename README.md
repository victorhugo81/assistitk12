# AssistITK12

[![CI](https://github.com/victorhugo81/assistitk12_dev/actions/workflows/ci.yml/badge.svg)](https://github.com/victorhugo81/assistitk12_dev/actions/workflows/ci.yml)

![AssistITK12 Logo](/application/static/img/logo.png)

AssistITK12 is a web-based ticketing system designed to help school districts manage support requests, maintenance issues, and other technical problems. It's built with Flask and Bootstrap to provide a user-friendly and efficient solution.

[AssistITK12.com](https://assistitk12.com)

## Features

- **Issue Tracking**: Create, manage, and track support tickets with status updates and comments.
- **Priority & SLA Tracking**: Tickets are Urgent, Normal or Low priority, each with a target resolution time (defaults 4 hours, 3 days, 7 days; adjustable by admins). Tickets past their target are flagged Overdue in the ticket list, on the ticket page, and on the dashboard.
- **Device Linking**: Attach a Chromebook or other device's asset tag or serial number to a ticket. The ticket list can be filtered by device, and each ticket links to other tickets for the same device to show its repair history.
- **CSV Export**: Staff can download the ticket list as a CSV file, with exactly the filters currently applied (site, status, overdue, priority, assignee, category, device, and created-date range), for reports to the board or district.
- **Ticket History**: Every ticket keeps a read-only record of who changed its status, assignee, priority, escalation or category, and when, shown on the ticket page. The record is kept even if the ticket is deleted.
- **Ticket Notification Bell**: Admins, Specialists, and Technicians see a live count of new tickets in the top navbar, scoped to the sites they're allowed to see, with a dropdown of recent tickets that clears once opened.
- **Ticket Assignment**: Assign tickets to technicians and escalate when needed.
- **File Attachments**: Attach files to tickets for additional context.
- **Email Notifications**: Automated email alerts for ticket events (created, assigned, status changes, escalations, and new comments).
- **User Management**: Create and manage user accounts with role-based access control (Admin, Specialist, Technician).
- **Organization Settings**: Configure organization name, logo, and SMTP email settings with encrypted credential storage.
- **Site Management**: Manage multiple school locations and associate tickets and users to sites.
- **Reporting**: Generate reports to track trends and identify areas for improvement.
- **Data Visualization**: Charts and graphs to visualize common technical issues and trends.
- **Notifications**: Configurable system-wide notification messages.
- **Bulk User Upload**: Import multiple users at once via CSV file using a provided template.
- **FTP Integration**: Configure FTP connections and schedule automated file transfers with start/stop date support.
- **Scheduled Jobs**: Background task scheduler for automated operations such as FTP transfers.
- **Login Lockout**: Accounts are automatically locked after repeated failed login attempts.
- **Encrypted User Emails**: User email addresses are stored encrypted in the database.

## Design System

The interface uses a clean, minimal visual style rather than the gradient-and-shadow "admin template" look of earlier versions:

- **Color** — teal brand primary (`#12707F`) with a muted slate secondary and a warm terracotta accent used sparingly for calls-to-action and active states; semantic success/warning/danger/info colors are shared with Bootstrap's own utilities so everything stays consistent.
- **Typography** — Inter throughout, with a deliberate size/weight hierarchy instead of uniform bold headings.
- **Layout** — each page opens with a plain typographic title (icon in a small teal chip) directly on the background, with the content on a single clean white surface; tables use dividers rather than zebra stripes.
- **Components** — softly rounded cards, buttons, inputs, and pill badges on one consistent radius scale; quiet diffuse shadows for elevation (never glows or gradients); a solid dark sidebar with a left-border active indicator.
- **Motion** — subtle and purposeful: page content fades in on navigation, buttons and dashboard cards lift slightly on hover, flash messages slide in. Everything is disabled automatically for users with `prefers-reduced-motion` enabled.
- **Responsive** — filters, toolbars, and stat cards stack to full width on phones; wide tables scroll horizontally inside their card.
- **Accessibility** — visible focus rings on every interactive element, borders on all buttons/inputs for non-text contrast, and tinted (not solid-fill) alert boxes for readable status messages.

All of it lives in `application/static/css/style.css` as CSS custom properties — no build step or CSS preprocessor is required.

## Application Versions

- **Python 3.13+**
- **Flask 3.1.2**
- **See pyproject.toml** for a complete list of package dependencies

## Installation

### Prerequisites

- [Git](https://git-scm.com/downloads/linux)
- [UV: Ultra fast Python package manager](https://docs.astral.sh/uv/getting-started/installation/#standalone-installer)
- [Python 3.13+](https://docs.astral.sh/uv/concepts/python-versions/#installing-a-python-version)
- [MySQL Server](https://dev.mysql.com/doc/mysql-getting-started/en/)


### Step 1: Clone the ASSISTITK12 repository

```bash
git clone https://github.com/victorhugo81/assistitk12
```
```bash
cd assistitk12
```

### Step 2: Set up a virtual environment
Choose the instructions appropriate for your OS.

**Windows:**
```bash
uv venv .venv
```
```bash
.venv\Scripts\activate
```

**MacOS/Linux:**
```bash
uv venv .venv
```
```bash
source .venv/bin/activate
```

### Step 3: Initialize UV project and install dependencies

```bash
uv sync
```

### Step 4: APP Database Setup

> **Important:** Don't commit your `.env` file to version control. Make sure it's added to `.gitignore` to protect sensitive information.

These scripts create:
- Default ticket statuses (Open, In Progress, Completed)
- Priority levels (Low, Medium, High, Critical)
- Common issue categories
- An `.env` file containing configuration settings and secrets such as API keys, database credentials, or Flask settings outside your source code

**1. Create `.env` file and MySQL database**

This script will create a file named `.env` in your project's root directory. Edit the generated `.env` to use your actual database values.

```bash
cd installation
```
```bash
python create_env.py
```

```
# .env file
# An Application SECRET_KEY is a randomly generated string of characters used for security purposes.
SECRET_KEY=your_secure_random_key_here

# Database Connection URI
DATABASE_URL=mysql+pymysql://username:password@localhost/assistitk12
```

**2. Seed database with initial app data**

Run the seed script to populate the database with initial data (including status types, priority levels, and categories):

```bash
python seed_data.py
```


### Step 5: Start Flask development server
```bash
cd ..
```
```bash
flask --app main.py run
```



## Usage

### Accessing the application

Open a web browser and navigate to the URL displayed in your terminal (usually http://127.0.0.1:5000/).

### Login

Enter the admin email and password you previously configured.
- Password must be at least 12 characters long and contain uppercase letters, lowercase letters, numbers, and special characters.

![Login Screen](https://apps.zavistar.com/wp-content/uploads/2025/05/screenshot-login.png)

### Dashboard - Data Visualization

The dashboard provides an overview of all tickets, their statuses, and key metrics to help identify trends and areas for improvement.

![Dashboard](https://apps.zavistar.com/wp-content/uploads/2025/05/screenshot-dashboard-scaled.png)

### Creating a ticket

1. Click on Tickets in the sidebar
2. Click the "Add Ticket" button
3. Fill in the required details
4. Click the "Submit Ticket" button

![Create Ticket](https://apps.zavistar.com/wp-content/uploads/2025/05/screenshot-new-ticket-1536x820.png)

## Troubleshooting

### Database Connection Issues

- Ensure your MySQL server is running
- Verify the credentials in your `.env` file
- Check that the specified database exists

### Migration Errors

If you encounter database migration errors:

```bash
flask db upgrade
```

If `flask db current` prints nothing at all (no revision), the database's schema was likely created directly from the models (e.g. via `db.create_all()`) rather than through migrations, so Alembic has no record of where it stands. Running `flask db upgrade` in that state tries to replay the **entire** migration history from scratch and will fail once it hits a table/column that already exists. Before upgrading, compare the actual columns (`DESCRIBE` each table, or inspect via SQLAlchemy) against a specific migration revision in `migrations/versions/`, then run `flask db stamp <that revision>` to record the true starting point — only then run `flask db upgrade`, which will apply just the remaining steps.

### Missing Dependencies

If you encounter missing module errors:

```bash
uv sync
```

## Security

AssistITK12 includes the following security measures:

- **Rate limiting** — brute force / abuse protection via Flask-Limiter: 10 attempts/min per IP on login, 10/min on password-set and test-email, 20/min on ticket comments, plus a 200/hour, 50/minute default across every other route (static assets are exempted).
- **Login lockout** — accounts are automatically locked for 15 minutes after 5 failed attempts.
- **Anti-enumeration login responses** — login always shows one generic failure message and always runs a password-hash comparison (against a dummy hash for unknown emails), so neither the message nor the response time reveals whether an account exists, is inactive, or is locked.
- **Account status enforcement** — inactive users cannot authenticate.
- **Site-scoped ticket access** — Technicians can only view/edit/comment on/download attachments from tickets at their own site, matching the scoping already applied to the ticket list (enforced centrally via `can_access_ticket()` in `application/routes/common.py`).
- **CSRF protection** — all forms are protected using Flask-WTF.
- **Content-Security-Policy with per-request nonces** — inline `<script>` blocks are allowed only via a fresh nonce issued per request; `'unsafe-inline'` is not used for scripts.
- **Password hashing** — passwords are hashed using werkzeug's secure default (scrypt).
- **Password complexity** — minimum 12 characters with uppercase, lowercase, number, and special character required.
- **Temporary password enforcement** — bulk-uploaded users receive a random temporary password and must change it before accessing the application.
- **Encrypted SMTP/FTP credentials** — SMTP and FTP passwords are stored encrypted using Fernet symmetric encryption; saving FTP settings without TLS shows an explicit cleartext-transmission warning.
- **Encrypted user emails** — user email addresses are stored encrypted in the database using Fernet symmetric encryption.
- **Role-based access control** — routes are protected based on user role (Admin, Specialist, Technician). Non-admin staff cannot edit Admin accounts, escalate their own role, or manage users at another site.
- **Account-deletion safeguards** — an Admin can't delete their own account or the last remaining Admin account.
- **Secure-by-default configuration** — an unspecified/omitted app config resolves to `ProductionConfig` rather than debug mode (see [Production Deployment](#production-deployment)).
- **Dependency scanning** — `pip-audit` runs in CI (`.github/workflows/ci.yml`) on every push to `main`, every pull request, and weekly, and fails the build if any dependency has a known vulnerability. Run it locally with `uv run pip-audit`.

## Production Deployment

For production environments:

1. Use a production WSGI server like Gunicorn, passing the production config explicitly:
   ```bash
   uv add gunicorn
   gunicorn -w 4 "main:create_app('production')"
   ```
   > **Important:** `create_app()` with no argument now resolves to `ProductionConfig` by default (secure-by-default), but always pass `'production'` explicitly in the launch command anyway — don't rely on the default alone.

   > **Scheduler and workers:** only one worker runs the background scheduler (the FTP import). It is chosen by a lock file in `instance/scheduler.lock`, so every worker must share the same `instance/` folder. Don't use `gunicorn --preload`: the scheduler would then run in the master process.

   > **Attachments:** ticket attachments are stored in `instance/attachments/` (set `ATTACHMENT_DIR` to use another path). Back this folder up, and don't serve it from your web server: downloads must go through the app so access checks apply.

2. Set up a reverse proxy with Nginx or Apache

3. Update your `.env` file with production settings:
   ```
   SECRET_KEY=your_strong_random_key_here
   DATABASE_URL=mysql+pymysql://username:password@localhost/assistitk12
   RATELIMIT_STORAGE_URI=redis://localhost:6379/0
   ```
   > **Note:** In production, set `RATELIMIT_STORAGE_URI` to a Redis instance. The default in-memory storage does not persist across restarts or scale across multiple workers.

4. For **local development only**, add `FLASK_CONFIG=development` to your `.env` (or run `flask --app "main:create_app('development')" run`). Without it, `flask run` now also defaults to the secure production config, and `SESSION_COOKIE_SECURE=True` will prevent session cookies from being sent over plain HTTP.

## Contributing

We welcome contributions from the community!

1. Fork the repository
2. Create a new branch:
   ```bash
   git checkout -b feature-branch
   ```
3. Make your changes and commit them:
   ```bash
   git commit -m "Description of your changes"
   ```
4. Push to the branch:
   ```bash
   git push origin feature-branch
   ```
5. Create a pull request on GitHub

## License

AssistITK12 is licensed under the GNU General Public License v3. See the LICENSE file for more details.

## Contact

For questions or suggestions, please open an issue on GitHub or contact me at contact@victorhugosolis.com.

## Disclaimer

AssistITK12 is still under development and may contain bugs or limitations. We are committed to improving the software and welcome your feedback.

## Project Structure Tree

```
assistitk12/
├── application/
│   ├── __init__.py
│   ├── models.py
│   ├── forms.py
│   ├── routes/          # page routes, split by area (one blueprint)
│   ├── utils.py
│   ├── email_utils.py
│   ├── scheduled_jobs.py
│   ├── static/
│   │   ├── css/
│   │   ├── download/
│   │   │   └── user_bulk_template_upload.csv
│   │   ├── js/
│   │   └── img/
│   └── templates/
│       ├── includes/
│       │   ├── footer.html
│       │   └── nav.html
│       ├── add_notification.html
│       ├── add_role.html
│       ├── add_site.html
│       ├── add_ticket.html
│       ├── add_title.html
│       ├── add_user.html
│       ├── base.html
│       ├── bulk_upload_data.html
│       ├── change_password.html
│       ├── edit_notification.html
│       ├── edit_role.html
│       ├── edit_site.html
│       ├── edit_ticket.html
│       ├── edit_title.html
│       ├── edit_user.html
│       ├── error.html
│       ├── index.html
│       ├── login.html
│       ├── notifications.html
│       ├── organization.html
│       ├── profile.html
│       ├── roles.html
│       ├── sites.html
│       ├── tickets.html
│       ├── titles.html
│       └── users.html
├── migrations/
│   └── versions/
├── tests/
│   ├── conftest.py
│   ├── test_auth.py
│   ├── test_crud.py
│   ├── test_security.py
│   ├── test_tickets.py
│   └── test_users.py
├── installation/
│   ├── create_env.py
│   └── seed_data.py
├── main.py
├── config.py
├── pyproject.toml
├── CHANGELOG.md
├── CODE_OF_CONDUCT.md
└── uv.lock
```
