from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .email_backend import GmailEmailBackendError


VERIFICATION_TOKEN_SALT = 'accounts.email-verification'


class EmailVerificationDeliveryError(Exception):
    pass


def send_verification_email(user, request):
    token = signing.dumps(
        {'user_id': user.pk, 'email': user.email},
        salt=VERIFICATION_TOKEN_SALT,
        compress=True,
    )
    verification_url = request.build_absolute_uri(
        reverse('verify_email', kwargs={'token': token}),
    )
    message = render_to_string('accounts/email_verification.txt', {
        'username': user.get_username(),
        'verification_url': verification_url,
        'expiry_hours': max(1, settings.EMAIL_VERIFICATION_TOKEN_MAX_AGE // 3600),
    })
    try:
        sent_count = send_mail(
            'Verify your StudentSense email',
            message,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=False,
        )
    except (GmailEmailBackendError, ImproperlyConfigured) as error:
        raise EmailVerificationDeliveryError('The verification email could not be sent.') from error
    if sent_count != 1:
        raise EmailVerificationDeliveryError('The verification email could not be sent.')

    profile = user.studentprofile
    profile.email_verification_sent_at = timezone.now()
    profile.save(update_fields=['email_verification_sent_at'])


def get_user_from_verification_token(token):
    try:
        payload = signing.loads(
            token,
            salt=VERIFICATION_TOKEN_SALT,
            max_age=settings.EMAIL_VERIFICATION_TOKEN_MAX_AGE,
        )
    except signing.SignatureExpired as error:
        raise EmailVerificationExpired from error
    except (signing.BadSignature, TypeError, ValueError) as error:
        raise EmailVerificationInvalid from error

    if not isinstance(payload, dict) or not isinstance(payload.get('email'), str):
        raise EmailVerificationInvalid

    user = get_user_model().objects.filter(
        pk=payload.get('user_id'),
        studentprofile__isnull=False,
    ).select_related('studentprofile').first()
    if not user or not constant_time_compare(user.email.casefold(), payload['email'].casefold()):
        raise EmailVerificationInvalid
    return user


class EmailVerificationExpired(Exception):
    pass


class EmailVerificationInvalid(Exception):
    pass
