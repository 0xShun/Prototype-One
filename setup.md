# StudentSense: Local Setup

This guide explains how to run StudentSense on a Windows, macOS, or Linux
computer. The local development server uses SQLite and does not require a
hosted database or internet connection after Python packages have been
installed.

## What you need

- The complete StudentSense project folder.
- Python 3.11 or newer.
- Internet access for the initial Python package installation. If internet is
  unavailable, the required packages must be available locally before setup.
- A modern web browser.

## 1. Open a terminal in the project folder

Open PowerShell, Command Prompt, Terminal, or another shell and change to the
folder containing `manage.py`. For example:

```text
cd path/to/studentsense-mobile-app
```

Confirm that `manage.py` and `requirements.txt` are in this folder.

## 2. Create and activate a Python virtual environment

The virtual environment keeps this project's packages separate from other
Python projects.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell says script execution is disabled, use Command Prompt instead:

```cmd
py -m venv .venv
.venv\Scripts\activate.bat
```

If `py` is not available, replace it with `python`.

### macOS or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
```

After activation, the terminal prompt usually shows `(.venv)`.

## 3. Install the project dependencies

With the virtual environment active, run:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The requirements include Django and the packages used by the application's
model and messaging features.

## 4. Create or update the local database

Run the database migrations:

```bash
python manage.py migrate
```

This creates or updates `db.sqlite3` in the project folder. The database stores
local accounts and application data. If a database already exists, back it up
before making changes; migrations update its schema and do not reset its data.

You can check the installation with:

```bash
python manage.py check
```

## 5. Start the application

Run the development server on the local computer:

```bash
python manage.py runserver 127.0.0.1:8000
```

Keep the terminal open while using the app. In a browser on the same computer,
visit:

```text
http://127.0.0.1:8000/
```

To stop the server, return to the terminal and press `Ctrl+C`.

## 6. Sign in for the first time

Database migrations create a local counselor support-admin account:

- Username: `counselor_admin`
- Initial demo password: `StrongPass123!`

Change this password before entering real student data. With the virtual
environment active, run:

```bash
python manage.py changepassword counselor_admin
```

Treat the initial credential as a setup/demo password, not as a secure
production credential.

All new accounts must verify their email before signing in. Teacher and
counselor accounts must also be approved by the support administrator after
email verification.

## Email verification and Gmail delivery

In local development, verification emails are printed in the terminal running
`runserver`; open the link shown there to verify a new account. This is the
default and does not send real email.

To send real verification email through the configured Gmail account:

1. In Google Cloud, enable the Gmail API, configure the OAuth consent screen
   with the `gmail.send` scope, and add the Gmail account as a test user if the
   app is in testing mode.
2. Download a **Desktop app** OAuth client JSON file. Keep it private and do
   not commit it to Git.
3. From the project folder, authorize the account:

   ```bash
   python manage.py authorize_gmail --client-secrets /path/to/client_secret.json
   ```

   Follow the URL printed in the terminal and finish Google's consent steps.
   The command saves `gmail-oauth-token.json` in the project folder by default;
   this file contains private credentials and must also stay out of Git.
4. Set the following environment variables before starting the server:

   ```text
   EMAIL_BACKEND=accounts.email_backend.GmailApiEmailBackend
   DEFAULT_FROM_EMAIL=StudentSense <studentsense953@gmail.com>
   ```

   `GMAIL_OAUTH_TOKEN_FILE` can be set if the token file is stored elsewhere.

Google OAuth apps left in external testing mode may issue refresh tokens that
expire after seven days. Real delivery depends on Gmail authorization remaining
valid. If authorization expires, run `authorize_gmail` again. Never share the
OAuth client JSON or token file.

## Local use, network access, and offline limitations

- When the server is running on the same computer, the app works through
  `127.0.0.1` without an internet connection. The initial package installation
  still requires internet unless the packages have already been obtained.
- `127.0.0.1` is reachable only from the computer running the server. To use
  another device, the computer and device need a shared local network and the
  server must be deliberately configured to listen on that network.
- This is a Django development server, not an internet-facing deployment.
  Do not expose it to a public or untrusted network.
- The browser app is not a fully offline application. It needs the local
  Django server for sign-in, saving Wellbeing Checks, loading records, and messaging.
  A cached page or installed PWA does not replace the server.

## Possible next support level model

The result and analytics pages can show an experimental estimate of a
student's possible next support level. It is separate from the current,
score-based result and does not trigger alerts.

The model requires at least two consecutive Wellbeing Checks using the same
questionnaire version and a matching trained artifact. For version 2, the
artifact files are written to:

- `model_prototype/model_artifacts/multinomial_support/version_2/model.joblib`
- `model_prototype/model_artifacts/multinomial_support/version_2/metadata.json`

These generated artifacts are not included in the project by default. Training
requires at least 30 same-version transitions and all three support levels in
both student-level training and test partitions. With too little version 2
history, the app still runs normally but shows that the model is unavailable.
Do not create a forecast artifact from fabricated transitions.

Once enough appropriate history is available, the model can be trained from
the local database with the virtual environment active:

```bash
python -m model_prototype.train_multinomial_support_model
```

This command trains the current questionnaire version by default. The model
is experimental and non-diagnostic; it does not replace the current result.

## Common issues

- **`python` or `py` is not recognized:** Install Python 3.11 or newer, then
  reopen the terminal. On Windows, enable the Python launcher or add Python to
  `PATH`.
- **The page cannot connect:** Confirm that the server is still running and
  open `http://127.0.0.1:8000/` on the same computer.
- **Port 8000 is already in use:** Start the server on another local port, for
  example `python manage.py runserver 127.0.0.1:8001`, and open
  `http://127.0.0.1:8001/`.
- **A dependency fails to install:** Check that the virtual environment is
  active and that the computer has internet access, then retry the `pip
  install` command.
- **The database reports missing tables or columns:** Run
  `python manage.py migrate` from the project folder.
- **The model support signal is missing:** Confirm that both version 2 model
  files listed above are present in the project folder.
- **The browser shows an old version after code updates:** Refresh the page.
  If it still looks stale, clear the site's cached data/service worker for
  `127.0.0.1` and reload.
