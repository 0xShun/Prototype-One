import base64
import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail.backends.base import BaseEmailBackend
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError


GMAIL_SEND_SCOPE = 'https://www.googleapis.com/auth/gmail.send'


class GmailEmailBackendError(Exception):
    pass


class GmailApiEmailBackend(BaseEmailBackend):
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
            token_file.write_text(credentials.to_json(), encoding='utf-8')
            os.chmod(token_file, 0o600)
        return credentials

    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        try:
            service = build('gmail', 'v1', credentials=self._credentials(), cache_discovery=False)
            sent_count = 0
            for email_message in email_messages:
                raw_message = base64.urlsafe_b64encode(
                    email_message.message().as_bytes(),
                ).decode('ascii')
                service.users().messages().send(
                    userId='me',
                    body={'raw': raw_message},
                ).execute()
                sent_count += 1
            return sent_count
        except (GoogleAuthError, HttpError, OSError, ValueError) as error:
            if self.fail_silently:
                return 0
            raise GmailEmailBackendError('Gmail API could not send the email.') from error
