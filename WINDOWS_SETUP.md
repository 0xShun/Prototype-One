# StudentSense Windows Setup

This guide covers setting up and running StudentSense locally on Windows.

## Requirements

- Windows 10 or later
- 64-bit Python 3.11 is recommended
- Internet access for the initial dependency installation
- A modern web browser

## Preparing a ZIP for your client

Create the ZIP from the current project folder so it includes your latest
source changes, including untracked migrations and files. A ZIP downloaded from
GitHub will not include uncommitted local changes.

Include the application source folders, migrations, `templates/`, `static/`,
`manage.py`, `requirements.txt`, and this setup guide. Do not include:

- `.venv/` or `venv/` — the client creates their own environment.
- `.git/` — it is not needed to run the app.
- `.env` or `.env.*` files, which may contain secrets.
- `client_secret*.json` and `gmail-oauth-token.json`, which contain private
  Google OAuth credentials.
- `db.sqlite3` or `media/` if they contain real or private data. A fresh
  database is created by the migrations.
- Python caches, logs, or generated test files.

With a fresh database, migrations create the counselor administrator, but
there are no pre-created student or teacher demo accounts. If you want to
provide a pre-populated demo database, prepare and review a sanitized copy
separately instead of sending your working `db.sqlite3`.

The version 2 possible-next-support estimate needs both files under
`model_prototype/model_artifacts/multinomial_support/version_2/`. Include
`model.joblib` and `metadata.json` if the client should see the estimate.
This artifact directory is ignored by Git, so a GitHub ZIP will not contain
it; verify the files are in your archive. Without them, the rest of the app
still runs, but the estimate is unavailable.

## 1. Open a terminal in the project folder

Open PowerShell or Command Prompt in the folder containing `manage.py` and `requirements.txt`.

## 2. Create and activate a virtual environment

In PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

In Command Prompt:

```bat
py -m venv .venv
.venv\Scripts\activate.bat
```

If `py` is not recognized, use `python` instead. If PowerShell blocks activation, use the Command Prompt instructions or run the environment's Python directly as `.venv\Scripts\python.exe`.

## 3. Install dependencies

With the virtual environment active:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

`requirements.txt` includes the app's Python dependencies, including the
experimental model-inference libraries. `requirements-dev.txt` is for
development, browser tests, and model research/report scripts; it is not
needed for a client to run the app.

## 4. Set up the database

Run the current Django migrations and check the project configuration:

```powershell
python manage.py migrate
python manage.py check
```

The migrations create or update the local SQLite database and apply the current
schema, including staff access statuses and email verification. Existing
accounts are marked verified so current users are not locked out. No manual
database changes are needed.

## 5. Start the development server

```powershell
python manage.py runserver 127.0.0.1:8000
```

Keep the terminal open while using the app, then visit <http://127.0.0.1:8000/> in your browser. Press `Ctrl+C` in the terminal to stop the server.

This binds the development server to your own computer. Do not expose Django's development server to the public internet.

## 6. Sign in and manage accounts

On a fresh local database, the seeded counselor administrator is:

- **Username:** `counselor_admin`
- **Password:** `StrongPass123!`

Change the demo password before using the app with real or sensitive information:

```powershell
python manage.py changepassword counselor_admin
```

All new accounts must verify their email before signing in. Teacher and
counselor accounts also need approval from the counselor administrator after
verification. With the default local email backend, verification links are
printed in the terminal running the server. Open the link there to verify the
account. To configure real Gmail delivery, follow the **Email verification
and Gmail delivery** section in [setup.md](./setup.md). The Staff Approvals
page supports approving, disabling, and reactivating staff accounts.

## Experimental next-support estimate

The possible-next-support estimate is experimental and separate from the
current score-based support level. For questionnaire version 2, the app looks
for:

- `model_prototype/model_artifacts/multinomial_support/version_2/model.joblib`
- `model_prototype/model_artifacts/multinomial_support/version_2/metadata.json`

The estimate requires at least two consecutive Wellbeing Checks with the same
questionnaire version. If either model file is missing, the app still works
but reports the estimate as unavailable. The current local artifact is a
research/demo model; its metadata reports 290 transitions from 10 students.
It is not validated against real-world wellbeing outcomes, is not a
diagnosis, and must not be used to make decisions about individual students.

## Troubleshooting

- If `python` or `py` is not recognized, install Python 3.11 or newer and reopen the terminal.
- If package installation fails, confirm that the virtual environment is active and rerun the installation command.
- If the app reports database schema errors, run `python manage.py migrate` again.
- If port 8000 is already in use, stop the other local server or start this one on another port, for example `python manage.py runserver 127.0.0.1:8001`.
