import json
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib import messages
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .forms import (
    CounselorRegistrationForm,
    EmailVerificationResendForm,
    StaffAwareAuthenticationForm,
    StudentRegistrationForm,
    TeacherRegistrationForm,
)
from .models import PushSubscription, UserNotification
from .verification import (
    EmailVerificationDeliveryError,
    EmailVerificationExpired,
    EmailVerificationInvalid,
    get_user_from_verification_token,
    send_verification_email,
)


logger = logging.getLogger(__name__)


class CustomLoginView(LoginView):
    template_name = 'accounts/login.html'
    authentication_form = StaffAwareAuthenticationForm


class CustomLogoutView(LogoutView):
    next_page = '/'
    http_method_names = ['get', 'post', 'head', 'options']

    def get(self, request, *args, **kwargs):
        return self.post(request, *args, **kwargs)


def register(request):
    roles = {
        'student': StudentRegistrationForm,
        'teacher': TeacherRegistrationForm,
        'counselor': CounselorRegistrationForm,
    }
    role = request.POST.get('role', 'student') if request.method == 'POST' else request.GET.get('role', 'student')
    if role not in roles:
        return HttpResponseBadRequest('Choose a valid account type.')
    form_class = roles[role]
    if request.method == 'POST':
        form = form_class(request.POST)
        if form.is_valid():
            user = form.save()
            request.session['pending_verification_email'] = user.email
            request.session['pending_verification_role'] = role
            _send_verification_link(request, user)
            return redirect('verification_sent')
    else:
        form = form_class()
    return render(request, 'accounts/register.html', {'form': form, 'role': role})


def register_teacher(request):
    if request.method == 'POST':
        form = TeacherRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            request.session['pending_verification_email'] = user.email
            request.session['pending_verification_role'] = 'teacher'
            _send_verification_link(request, user)
            return redirect('verification_sent')
    else:
        form = TeacherRegistrationForm()
    return render(request, 'accounts/register_teacher.html', {'form': form})


def _send_verification_link(request, user):
    try:
        send_verification_email(user, request)
    except EmailVerificationDeliveryError:
        logger.exception('Could not send an email verification link for user id %s.', user.pk)
        messages.error(
            request,
            'Your account was created, but the verification email could not be sent. Please request another link.',
        )
    else:
        messages.success(request, 'Check your email for a verification link before signing in.')


def verification_sent(request):
    return render(request, 'accounts/verification_sent.html', {
        'email': request.session.pop('pending_verification_email', ''),
        'role': request.session.pop('pending_verification_role', ''),
        'email_printed_to_console': (
            settings.EMAIL_BACKEND == 'django.core.mail.backends.console.EmailBackend'
        ),
    })


def verify_email(request, token):
    try:
        user = get_user_from_verification_token(token)
    except EmailVerificationExpired:
        result = 'expired'
    except EmailVerificationInvalid:
        result = 'invalid'
    else:
        profile = user.studentprofile
        if profile.email_verified_at is not None:
            result = 'already_verified'
        else:
            profile.email_verified_at = timezone.now()
            profile.save(update_fields=['email_verified_at'])
            if profile.is_teacher or profile.is_counselor:
                if profile.staff_access_status == profile.StaffAccessStatus.ACTIVE:
                    user.is_active = True
                    user.save(update_fields=['is_active'])
                result = 'verified_staff'
            else:
                user.is_active = True
                user.save(update_fields=['is_active'])
                result = 'verified_student'
    return render(request, 'accounts/email_verification_result.html', {'result': result})


@require_http_methods(['GET', 'POST'])
def resend_verification(request):
    form = EmailVerificationResendForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email']
        user = get_user_model().objects.filter(
            email__iexact=email,
            studentprofile__isnull=False,
        ).select_related('studentprofile').first()
        if user and user.studentprofile.email_verified_at is None:
            sent_at = user.studentprofile.email_verification_sent_at
            cooldown = settings.EMAIL_VERIFICATION_RESEND_COOLDOWN
            if sent_at is None or (timezone.now() - sent_at).total_seconds() >= cooldown:
                try:
                    send_verification_email(user, request)
                except EmailVerificationDeliveryError:
                    logger.exception('Could not resend an email verification link for user id %s.', user.pk)
                    messages.success(
                        request,
                        'If an unverified account exists for that address, check your inbox for a verification link.',
                    )
                else:
                    messages.success(
                        request,
                        'If an unverified account exists for that address, check your inbox for a verification link.',
                    )
            else:
                messages.success(
                    request,
                    'If an unverified account exists for that address, check your inbox for a verification link.',
                )
        else:
            messages.success(
                request,
                'If an unverified account exists for that address, a verification link has been sent.',
            )
        return redirect('resend_verification')
    return render(request, 'accounts/resend_verification.html', {'form': form})


def notifications(request):
    if not request.user.is_authenticated:
        return redirect('login')
    user_notifications = UserNotification.objects.filter(recipient=request.user)
    return render(request, 'accounts/notifications.html', {'user_notifications': user_notifications})


@require_POST
def mark_notification_read(request, notification_id):
    if not request.user.is_authenticated:
        return redirect('login')
    notification = UserNotification.objects.filter(recipient=request.user, id=notification_id).first()
    if notification:
        notification.mark_read()
        if notification.target_url:
            return redirect(notification.target_url)
    return redirect('notifications')


@require_POST
def mark_all_notifications_read(request):
    if not request.user.is_authenticated:
        return redirect('login')
    UserNotification.objects.filter(recipient=request.user, read_at__isnull=True).update(read_at=timezone.now())
    return redirect('notifications')


@require_POST
def push_subscription(request):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    try:
        payload = json.loads(request.body.decode('utf-8'))
        endpoint = payload['endpoint']
        keys = payload['keys']
        p256dh = keys['p256dh']
        auth = keys['auth']
    except (ValueError, TypeError, KeyError):
        return JsonResponse({'error': 'Invalid subscription payload'}, status=400)
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={'user': request.user, 'p256dh': p256dh, 'auth': auth},
    )
    return JsonResponse({'saved': True})


@require_POST
def push_unsubscription(request):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    try:
        payload = json.loads(request.body.decode('utf-8'))
        endpoint = payload['endpoint']
    except (ValueError, TypeError, KeyError):
        return JsonResponse({'error': 'Invalid subscription payload'}, status=400)
    PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
    return JsonResponse({'saved': True})


def notification_settings(request):
    if not request.user.is_authenticated:
        return redirect('login')
    return render(request, 'accounts/notification_settings.html', {
        'vapid_public_key': settings.WEBPUSH_VAPID_PUBLIC_KEY,
    })
