import base64
import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail.backends.base import BaseEmailBackend
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from requests.exceptions import RequestException


GMAIL_SEND_SCOPE = 'https://www.googleapis.com/auth/gmail.send'
GMAIL_SEND_URL = 'https://gmail.googleapis.com/gmail/v1/users/me/messages/send'


class GmailEmailBackendError(Exception):
    pass


class GmailApiEmailBackend(BaseEmailBackend):
    def _save_credentials(self, token_file, credentials):
        token_file.write_text(credentials.to_json(), encoding='utf-8')
        os.chmod(token_file, 0o600)

    def _credentials(self):
        token_file = Path(settings.GMAIL_OAUTH_TOKEN_FILE)
        if not token_file.is_file():
            raise ImproperlyConfigured(
                'Gmail OAuth is not authorized. Run "python manage.py authorize_gmail" first.'
            )

        credentials = Credentials.from_authorized_user_file(
            str(token_file),
            scopes=[GMAIL_SEND_SCOPE],
        )
        if credentials.expired:
            if not credentials.refresh_token:
                raise ImproperlyConfigured(
                    'The Gmail OAuth token has expired and has no refresh token. Re-run authorize_gmail.'
                )
            credentials.refresh(Request())
            self._save_credentials(token_file, credentials)
        return credentials

    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        try:
            credentials = self._credentials()
            original_token = credentials.token
            session = AuthorizedSession(credentials)
            sent_count = 0
            try:
                for email_message in email_messages:
                    raw_message = base64.urlsafe_b64encode(
                        email_message.message().as_bytes(),
                    ).decode('ascii')
                    response = session.post(
                        GMAIL_SEND_URL,
                        json={'raw': raw_message},
                        timeout=30,
                    )
                    response.raise_for_status()
                    sent_count += 1
            finally:
                session.close()

            if credentials.token != original_token:
                self._save_credentials(Path(settings.GMAIL_OAUTH_TOKEN_FILE), credentials)
            return sent_count
        except (GoogleAuthError, RequestException, OSError, ValueError) as error:
            if self.fail_silently:
                return 0
            raise GmailEmailBackendError('Gmail API could not send the email.') from error
