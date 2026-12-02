import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from google_auth_oauthlib.flow import InstalledAppFlow

from accounts.email_backend import GMAIL_SEND_SCOPE


class Command(BaseCommand):
    help = 'Authorize StudentSense to send email through the configured Gmail account.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--client-secrets',
            help='Path to the downloaded Google OAuth client-secret JSON file.',
        )
        parser.add_argument(
            '--token-file',
            help='Path where the private Gmail OAuth token should be saved.',
        )

    def handle(self, *args, **options):
        client_secret_file = options['client_secrets'] or settings.GMAIL_OAUTH_CLIENT_FILE
        if not client_secret_file:
            candidates = list(settings.BASE_DIR.glob('client_secret*.json'))
            if len(candidates) != 1:
                raise CommandError(
                    'Set GMAIL_OAUTH_CLIENT_FILE or pass --client-secrets with exactly one client-secret JSON file.'
                )
            client_secret_file = candidates[0]
        client_secret_file = Path(client_secret_file)
        if not client_secret_file.is_file():
            raise CommandError(f'OAuth client-secret file not found: {client_secret_file}')

        token_file = Path(options['token_file'] or settings.GMAIL_OAUTH_TOKEN_FILE)
        try:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(client_secret_file),
                scopes=[GMAIL_SEND_SCOPE],
            )
        except (OSError, ValueError) as error:
            raise CommandError(f'Could not read the OAuth client-secret file: {error}') from error

        credentials = flow.run_local_server(
            port=0,
            open_browser=False,
            access_type='offline',
            prompt='consent',
        )
        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(credentials.to_json(), encoding='utf-8')
        os.chmod(token_file, 0o600)
        self.stdout.write(self.style.SUCCESS(f'Gmail authorization saved to {token_file}. Keep this file private.'))
