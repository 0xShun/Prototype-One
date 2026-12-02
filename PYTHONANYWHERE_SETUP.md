# PythonAnywhere Setup Guide (Prototype-One)

This project is prepared for deployment using environment variables and `collectstatic`.

## 1) Clone from GitHub on PythonAnywhere

```bash
git clone git@github.com:0xShun/Prototype-One.git
cd Prototype-One
```

## 2) Create and activate a virtualenv

Use a Python version that PythonAnywhere currently supports and matches your app choice on the Web tab.

This repo pins Django 5.2.x so it works with Python 3.10 on PythonAnywhere. Django 6.x requires Python 3.12+.

```bash
mkvirtualenv --python=/usr/bin/python3.10 prototypeone-venv
workon prototypeone-venv
pip install -r requirements.txt
```

## 3) Configure environment variables for production

In PythonAnywhere, set these in the Web app environment (or in the WSGI file if you prefer):

- `DJANGO_SECRET_KEY`: a strong secret value
- `DJANGO_DEBUG`: `false`
- `DJANGO_ALLOWED_HOSTS`: `yourusername.pythonanywhere.com`
- `DJANGO_CSRF_TRUSTED_ORIGINS`: `https://yourusername.pythonanywhere.com`
- `WEBPUSH_VAPID_PUBLIC_KEY`: public key used by browser push subscriptions
- `WEBPUSH_VAPID_PRIVATE_KEY`: private VAPID key, keep this secret
- `WEBPUSH_VAPID_SUBJECT`: administrator contact, for example `mailto:admin@school.edu`
- `EMAIL_BACKEND`: `accounts.email_backend.GmailApiEmailBackend`
- `DEFAULT_FROM_EMAIL`: `StudentSense <studentsense953@gmail.com>`
- `GMAIL_OAUTH_TOKEN_FILE`: absolute path to the private Gmail OAuth token file

If you later add a custom domain, append it to both host/origin values.

Generate a VAPID key pair in the project virtual environment with `vapid --gen --json`. Store the public and private keys in the PythonAnywhere environment or WSGI configuration, never in Git. If push keys are not configured, in-app notifications continue to work and browser push stays disabled.

New accounts must verify their email before signing in. Teacher and counselor
accounts additionally require counselor-administrator approval after email
verification. The Gmail OAuth client and token files are secrets; do not commit
them to Git or place them in a public static/media directory.

The Gmail backend uses Google Auth's Requests transport so it can use
PythonAnywhere's outbound proxy on free accounts. Keep `googleapis.com` on the
PythonAnywhere allowlist; paid accounts have unrestricted outbound access.

Authorize the Gmail account locally using the Desktop app client JSON:

```bash
python manage.py authorize_gmail --client-secrets /path/to/client_secret.json
```

Securely transfer the generated `gmail-oauth-token.json` to a private location
on PythonAnywhere, restrict its permissions to the application user, and set
`GMAIL_OAUTH_TOKEN_FILE` to that absolute path. The PythonAnywhere app does not
need the client-secret JSON to send mail. If the Google OAuth consent screen
remains in external testing mode, its refresh token may expire after seven
days; reauthorize and replace the token if delivery stops.

## 4) Create the Web app (Manual config)

In the Web tab:

1. Create a new app with **Manual Configuration** (not the Django preset).
2. Pick the same Python version as the virtualenv.
3. Set your virtualenv path to `/home/yourusername/.virtualenvs/prototypeone-venv`.
4. Set source code/working directory to `/home/yourusername/Prototype-One`.

## 5) Configure the PythonAnywhere WSGI file

Important: PythonAnywhere uses `/var/www/yourusername_pythonanywhere_com_wsgi.py`, not this repo's `studentsense/wsgi.py`.

Set it up like:

```python
import os
import sys

path = '/home/yourusername/Prototype-One'
if path not in sys.path:
    sys.path.insert(0, path)

os.environ['DJANGO_SETTINGS_MODULE'] = 'studentsense.settings'

from django.core.wsgi import get_wsgi_application
application = get_wsgi_application()
```

## 6) Run migrations and collect static files

```bash
cd /home/yourusername/Prototype-One
python manage.py migrate
python manage.py collectstatic --noinput
```

Running `migrate` creates or renames the main counselor account for demo access:

- Username: `counselor_admin`
- Password: `StrongPass123!`

If you already have `counselor_demo`, the migration renames the same account to `counselor_admin` without changing its password or associated records. If both usernames already exist, resolve the conflict before running the migration. Change the demo password before using the app with real users.

Students, teachers, and counselors can choose their account type on the registration page. Only `counselor_admin` can approve teacher and counselor accounts through **Staff approvals**; new staff accounts cannot sign in until their email is verified and they are approved. The page can also disable teachers, but does not disable approved counselors because they may have assigned cases or appointments.

Counselors can edit or delete an upcoming availability occurrence from its calendar day, including a booked appointment today that has not started. A booked time change keeps the appointment booked and sends the student a conversation message and notification; deleting it cancels the booking and notifies the student. Changes to older recurring rules apply only to the selected date.

Open conversations and the message list check for updates approximately every three seconds; the message badge checks every fifteen seconds on other pages. Updates pause in background tabs and retry after connection failures. This uses ordinary Django requests and works locally and on PythonAnywhere; run `collectstatic` and reload the web app after deploying the JavaScript.

## 7) Static files mapping in Web tab

Add static mapping:

- URL: `/static/`
- Directory: `/home/yourusername/Prototype-One/staticfiles`

Then click **Reload** on the Web tab.

## 8) Weekly elevated-support digest

The weekly counselor digest is an idempotent management command. Add a PythonAnywhere scheduled task to run every Monday, using the app virtual environment:

```bash
cd /home/yourusername/Prototype-One && workon prototypeone-venv && python manage.py send_weekly_elevated_digest
```

The command summarizes students whose latest result from the previous Monday-to-Monday period is Moderate. It records delivery per counselor and week, so rerunning the task does not send duplicates.

## 9) Optional sanity checks

```bash
python manage.py check --deploy
```

Address any warnings that matter for your launch stage.
