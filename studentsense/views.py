from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from accounts.models import StudentProfile
from counselor.models import StudentContactRequest
from intake.models import Result


def home(request):
    if not request.user.is_authenticated:
        return render(request, 'home.html')

    profile = getattr(request.user, 'studentprofile', None)
    if profile and profile.is_counselor:
        return render(request, 'home_counselor.html', {
            'student_count': StudentProfile.objects.filter(is_counselor=False).count(),
            'open_request_count': StudentContactRequest.objects.filter(
                status=StudentContactRequest.Status.OPEN,
            ).count(),
            'dashboard_url_name': 'counselor:dashboard',
        })

    if profile and profile.is_teacher:
        if not profile.is_teacher_approved:
            return render(request, 'accounts/teacher_pending.html')
        from counselor.models import TeacherReferral
        return render(request, 'home_teacher.html', {
            'referral_count': TeacherReferral.objects.filter(teacher=request.user).count(),
        })

    latest_result = (
        Result.objects.filter(intake_response__student=request.user)
        .order_by('-created_at')
        .first()
    )
    return render(request, 'home_student.html', {
        'latest_result': latest_result,
    })


@login_required
def more(request):
    profile = getattr(request.user, 'studentprofile', None)
    if profile and profile.is_counselor:
        role = 'counselor'
    elif profile and profile.is_teacher:
        role = 'teacher'
    else:
        role = 'student'
    return render(request, 'more.html', {'role': role})


def about(request):
    return render(request, 'about.html')


def page_not_found(request, exception):
    return render(request, 'error_page.html', {
        'error_title': 'Page not found',
        'error_message': 'The page you requested could not be found.',
    }, status=404)


def permission_denied(request, exception):
    return render(request, 'error_page.html', {
        'error_title': 'Access denied',
        'error_message': 'You do not have permission to access this page.',
    }, status=403)


def bad_request(request, exception):
    return render(request, 'error_page.html', {
        'error_title': 'Invalid request',
        'error_message': 'The request could not be processed.',
    }, status=400)


def offline_page(request):
    return render(request, 'offline.html')


def service_worker_js(request):
    service_worker_path = Path(settings.BASE_DIR) / 'static' / 'sw.js'
    content = service_worker_path.read_text(encoding='utf-8')
    return HttpResponse(content, content_type='application/javascript')
