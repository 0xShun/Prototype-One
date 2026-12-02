import json
import logging
import random
from pathlib import Path

from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.http import FileResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.urls import reverse

from recommendations.models import Recommendation
from recommendations.shap_service import support_factor_shap_values
from accounts.notifications import notify_user
from counselor.models import ContactMessage, StudentContactRequest

from .forms import IntakeResponseForm
from .constants import CURRENT_SURVEY_VERSION, LEGACY_SURVEY_VERSION
from .models import IntakeDraft, IntakeResponse, Result


logger = logging.getLogger(__name__)


def _survey_band(score, item_count):
    """Assign a provisional survey band, not a clinical cutoff."""
    minimum = item_count
    maximum = item_count * 5
    third = (maximum - minimum) / 3
    if score <= minimum + third:
        return 'Low'
    if score <= minimum + (third * 2):
        return 'Moderate'
    return 'High'


def _generate_survey_result(intake):
    bands = {
        'academic burnout': _survey_band(
            intake.academic_burnout_score,
            7 if intake.survey_version >= CURRENT_SURVEY_VERSION else 5,
        ),
        'academic stress and workload': _survey_band(intake.academic_stress_score, 5),
        'social media usage': _survey_band(intake.social_media_score, 6),
        'sleep patterns and habits': _survey_band(intake.sleep_patterns_score, 4),
    }
    stress_level = _support_level_for_bands(bands)

    factors = [name for name, band in bands.items() if band in {'Moderate', 'High'}]
    if stress_level == 'High':
        summary = 'Your responses show elevated concern across multiple areas of academic wellbeing.'
    elif stress_level == 'Moderate':
        summary = 'Your responses show some areas of academic wellbeing worth noticing.'
    else:
        summary = 'Your responses do not show elevated concern across the four measured areas.'
    return stress_level, factors, summary, bands


def _support_level_for_bands(bands):
    high_concern = [name for name, band in bands.items() if band == 'High']
    moderate_concern = [name for name, band in bands.items() if band == 'Moderate']
    if len(high_concern) >= 2 or (
        bands['academic burnout'] == 'High'
        and bands['academic stress and workload'] in {'Moderate', 'High'}
    ):
        stress_level = 'High'
    elif high_concern or len(moderate_concern) >= 2:
        stress_level = 'Moderate'
    else:
        stress_level = 'Low'
    return stress_level


def _recommendations_for_survey(factors, bands, survey_version):
    guidance = {
        'academic burnout': (
            'Try a short breathing exercise, plan brief rest breaks, and talk with student support if exhaustion continues.',
            'Pick one school task to pause or break into a smaller step, then take a short rest before continuing.',
            'If school feels exhausting for more than a few days, tell a trusted adult, teacher, or counselor what has been hardest.',
        ),
        'academic stress and workload': (
            'Break schoolwork into smaller steps, prioritize deadlines, and ask a teacher or counselor for help with workload pressure.',
            'Write down what is due next and choose one small task to start with.',
            'If several deadlines feel hard to manage, ask a teacher or counselor what to prioritize or where you can get help.',
        ),
        'social media usage': (
            'Set a small notification-free study window and protect your sleep from late-night scrolling.',
            'Try leaving your phone out of reach during one short study session and checking it during a planned break.',
            'If online time is affecting your mood or sleep, consider a gentle time limit and talk with someone you trust.',
        ),
        'sleep patterns and habits': (
            'Try a consistent wind-down routine and keep phones and computers away from your bed before sleep.',
            'Aim for a similar bedtime and wake-up time when your school schedule allows.',
            'Make the last part of the day calmer with a quiet activity, and avoid caffeine late in the day.',
        ),
    }
    block_item_counts = {
        'academic burnout': (
            7 if survey_version >= CURRENT_SURVEY_VERSION else 5
        ),
        'academic stress and workload': 5,
        'social media usage': 6,
        'sleep patterns and habits': 4,
    }
    shap_values = support_factor_shap_values(
        bands,
        block_item_counts,
        _survey_band,
        _support_level_for_bands,
    )
    factors = sorted(
        (
            factor for factor in factors
            if shap_values[factor] > 1e-12
        ),
        key=shap_values.__getitem__,
        reverse=True,
    )
    return [
        (factor, tip_text)
        for factor in factors
        for tip_text in guidance.get(factor, ())
    ]


def _checkin_prompt_for(user, latest=None):
    if latest is None:
        latest = Result.objects.filter(
            intake_response__student=user,
            archived_at__isnull=True,
        ).order_by('-created_at').first()
    if latest:
        days_since = max(0, (timezone.now() - latest.created_at).days)
        return {
            'checkin_standard_note': (
                'We recommend completing a Wellbeing Check twice a week. '
                f'Your last Wellbeing Check was {days_since} days ago. '
                'If your routine changes sooner, you can retake it anytime.'
            ),
        }
    return {
        'checkin_standard_note': (
            'We recommend completing a Wellbeing Check twice a week. '
            'You can retake this anytime. Twice-weekly Wellbeing Checks are a good rhythm for tracking changes.'
        ),
    }


def _next_support_model_context(results):
    results = list(results)
    latest_version = (
        results[0].intake_response.survey_version
        if results else None
    )
    compatible_results = []
    for result in results:
        if result.intake_response.survey_version != latest_version:
            break
        compatible_results.append(result)

    history_available = len(compatible_results) >= 2
    supported_versions = {LEGACY_SURVEY_VERSION, CURRENT_SURVEY_VERSION}
    model_unavailable = latest_version is not None and latest_version not in supported_versions
    model_unavailable_message = ''
    model_prediction = None

    if model_unavailable:
        model_unavailable_message = (
            'A next-support model is not available for this questionnaire version.'
        )
    elif history_available:
        try:
            from model_prototype.predict_multinomial_support import predict

            model_prediction = predict(compatible_results)
        except FileNotFoundError:
            logger.info('No trained next-support model artifact is available for this questionnaire version.')
            model_unavailable = True
            model_unavailable_message = (
                'A trained next-support model for this questionnaire version is not available yet.'
            )
        except (ImportError, OSError, ValueError):
            logger.exception('Unable to generate the offline next-support model estimate.')
            model_unavailable = True
            model_unavailable_message = (
                'A trained next-support model for this questionnaire version is not available yet.'
            )

    return {
        'model_prediction': model_prediction,
        'model_history_available': history_available,
        'model_history_message': (
            'Complete at least 2 Wellbeing Checks with this questionnaire version '
            'to see an estimated result.'
            if len(compatible_results) < len(results)
            else 'Complete at least 2 Wellbeing Checks to see an estimated result'
        ),
        'model_unavailable': model_unavailable,
        'model_unavailable_message': model_unavailable_message,
    }


@login_required
def save_draft(request):
    if request.method != 'POST':
        return render(request, 'intake/form.html', {'form': IntakeResponseForm()})

    try:
        data = json.loads(request.body.decode('utf-8'))
    except (ValueError, TypeError):
        return render(request, 'intake/form.html', {'form': IntakeResponseForm()})

    payload = data.get('payload', {})
    draft, _ = IntakeDraft.objects.get_or_create(student=request.user)
    draft.payload = payload
    draft.save(update_fields=['payload', 'updated_at'])
    return render(request, 'intake/form.html', {'form': IntakeResponseForm(initial=payload)})


@login_required
def create_intake(request):
    if request.method == 'POST':
        form = IntakeResponseForm(request.POST)
        if form.is_valid():
            intake = form.save(commit=False)
            intake.student = request.user
            intake.save()

            stress_level, factors, summary, bands = _generate_survey_result(intake)
            result = Result.objects.create(
                intake_response=intake,
                stress_level=stress_level,
                factors=json.dumps(factors),
                summary=summary,
            )
            for factor, tip_text in _recommendations_for_survey(
                factors,
                bands,
                intake.survey_version,
            ):
                Recommendation.objects.create(
                    result=result,
                    factor_name=factor,
                    tip_text=tip_text,
                )
            if stress_level == 'High':
                support_note = "This student's Wellbeing Check result is high and needs urgent assistance."
                counselors = list(get_user_model().objects.filter(studentprofile__is_counselor=True, is_active=True))
                if not counselors:
                    conversation = StudentContactRequest.objects.create(
                        student=request.user,
                        message=support_note,
                        initiated_by_system=True,
                        priority=StudentContactRequest.Priority.URGENT,
                        checkin_result=result,
                    )
                    ContactMessage.objects.create(
                        thread=conversation,
                        sender=ContactMessage.Sender.SYSTEM,
                        body=support_note,
                    )
                if counselors:
                    counselor = random.choice(counselors)
                    conversation = StudentContactRequest.objects.filter(
                        student=request.user,
                        assigned_counselor=counselor,
                    ).order_by('-is_general_chat', '-updated_at').first()
                    if conversation is None:
                        conversation = StudentContactRequest.objects.create(
                            student=request.user,
                            assigned_counselor=counselor,
                            message='A counselor conversation was started.',
                            initiated_by_system=True,
                            is_general_chat=True,
                        )
                        ContactMessage.objects.create(
                            thread=conversation,
                            sender=ContactMessage.Sender.SYSTEM,
                            body=conversation.message,
                        )
                    conversation.priority = StudentContactRequest.Priority.URGENT
                    conversation.status = StudentContactRequest.Status.OPEN
                    conversation.is_general_chat = True
                    conversation.dashboard_reviewed_at = None
                    conversation.checkin_result = result
                    conversation.save(update_fields=['priority', 'status', 'is_general_chat', 'dashboard_reviewed_at', 'checkin_result', 'updated_at'])
                    ContactMessage.objects.create(
                        thread=conversation,
                        sender=ContactMessage.Sender.SYSTEM,
                        body=support_note,
                    )
                    notify_user(
                        counselor,
                        kind='Urgent help',
                        title='Urgent student Wellbeing Check',
                        body=f'{request.user.get_full_name() or request.user.username} has a high Wellbeing Check result.',
                        target_url=reverse('counselor:dashboard'),
                    )
                notify_user(
                    request.user,
                    kind='Urgent help',
                    title='Urgent support follow-up',
                    body=(
                        'Your Wellbeing Check was flagged for urgent support follow-up.'
                        if counselors else
                        'Your Wellbeing Check was flagged for urgent support. No counselor is currently available; your request is awaiting review.'
                    ),
                    target_url=(
                        reverse('counselor:messages_home') if counselors else
                        f'{reverse("counselor:contact_request")}?request_id={conversation.pk}'
                    ),
                )
            return redirect('intake:result')
    else:
        draft = IntakeDraft.objects.filter(student=request.user).order_by('-updated_at').first()
        initial_data = draft.payload if draft else {}
        form = IntakeResponseForm(initial=initial_data)
    context = {'form': form}
    context.update(_checkin_prompt_for(request.user))
    return render(request, 'intake/form.html', context)


@login_required
def result_view(request):
    results = list(
        Result.objects.filter(intake_response__student=request.user, archived_at__isnull=True)
        .select_related('intake_response')
        .order_by('-created_at')
    )
    latest = results[0] if results else None
    recommendations = latest.recommendations.order_by('pk') if latest else []
    counselor_assigned = (
        latest.support_requests.filter(assigned_counselor__isnull=False).exists()
        if latest else False
    )
    context = {
        'result': latest,
        'recommendations': recommendations,
        'counselor_assigned': counselor_assigned,
        'result_area_chart': (
            _result_area_chart_data(latest.intake_response) if latest else None
        ),
    }
    context.update(_next_support_model_context(results))
    return render(request, 'intake/result.html', context)


def _result_area_chart_data(intake):
    definitions = (
        (
            'Academic burnout',
            'academic_burnout_score',
            'academic_burnout',
            ('Academic', 'burnout'),
        ),
        (
            'Academic stress and workload',
            'academic_stress_score',
            'academic_stress',
            ('Academic stress', '& workload'),
        ),
        (
            'Social media usage',
            'social_media_score',
            'social_media',
            ('Social media', 'usage'),
        ),
        (
            'Sleep patterns and habits',
            'sleep_patterns_score',
            'sleep_patterns',
            ('Sleep patterns', '& habits'),
        ),
    )
    x_positions = (60, 155, 250, 345)
    chart_top = 40
    chart_bottom = 205
    chart_height = chart_bottom - chart_top
    maxima = intake.survey_block_maxima
    factors = []

    for (label, score_attribute, maximum_key, chart_label_lines), x in zip(
        definitions, x_positions
    ):
        score = getattr(intake, score_attribute)
        maximum = maxima[maximum_key]
        question_count = maximum // 5
        average = score / question_count
        y = chart_bottom - average / 5 * chart_height
        factors.append({
            'label': label,
            'chart_label_lines': chart_label_lines,
            'average': average,
            'x': x,
            'y': f'{y:.1f}',
            'value_y': f'{max(chart_top + 14, y - 10):.1f}',
        })

    points = ' L '.join(f'{factor["x"]} {factor["y"]}' for factor in factors)
    area_path = (
        f'M {factors[0]["x"]} {chart_bottom} '
        f'L {points} L {factors[-1]["x"]} {chart_bottom} Z'
    )
    line_path = f'M {points}'
    aria_label = 'Average response by area on a scale of 1 to 5: ' + '; '.join(
        f'{factor["label"]}, {factor["average"]:.1f} out of 5'
        for factor in factors
    )
    ticks = [
        {'value': value, 'y': f'{chart_bottom - value / 5 * chart_height:.1f}'}
        for value in range(6)
    ]
    return {
        'factors': factors,
        'ticks': ticks,
        'area_path': area_path,
        'line_path': line_path,
        'aria_label': aria_label,
    }


@login_required
def history_view(request):
    results = (
        Result.objects.filter(intake_response__student=request.user, archived_at__isnull=True)
        .select_related('intake_response')
        .prefetch_related('recommendations')
        .order_by('created_at')
    )
    results = list(results)
    context = {'results': results}
    context.update(_checkin_prompt_for(request.user, results[-1] if results else False))
    return render(request, 'intake/history.html', context)


@login_required
def analytics_view(request):
    context = _analytics_context_for_user(request.user)
    return render(request, 'intake/analytics.html', context)


def _analytics_context_for_user(user):
    results = list(
        Result.objects.filter(
            intake_response__student=user,
            archived_at__isnull=True,
        )
        .select_related('intake_response')
        .order_by('-created_at')
    )
    latest = results[0] if results else None
    previous = results[1] if len(results) > 1 else None
    factor_definitions = [
        ('Academic burnout', 'academic_burnout_score', 'academic_burnout'),
        ('Academic stress and workload', 'academic_stress_score', 'academic_stress'),
        ('Social media usage', 'social_media_score', 'social_media'),
        ('Sleep patterns and habits', 'sleep_patterns_score', 'sleep_patterns'),
    ]
    factors = []
    if latest:
        maxima = latest.intake_response.survey_block_maxima
        same_version_as_previous = (
            previous is not None
            and previous.intake_response.survey_version == latest.intake_response.survey_version
        )
        for label, attribute, maximum_key in factor_definitions:
            maximum = maxima[maximum_key]
            score = getattr(latest.intake_response, attribute)
            previous_score = (
                getattr(previous.intake_response, attribute)
                if same_version_as_previous else None
            )
            factors.append({
                'label': label,
                'score': score,
                'maximum': maximum,
                'percent': round(score / maximum * 100),
                'change': score - previous_score if previous_score is not None else None,
            })
    return {
        'latest': latest,
        'previous': previous,
        'factors': factors,
        'checkin_count': len(results),
        'results': list(reversed(results[:6])),
        **_next_support_model_context(results),
    }


@login_required
def supporting_file_download(request, intake_id):
    intake = get_object_or_404(IntakeResponse.objects.select_related('student'), id=intake_id)
    is_counselor = getattr(getattr(request.user, 'studentprofile', None), 'is_counselor', False)
    if intake.student_id != request.user.id and not is_counselor:
        return HttpResponseForbidden('You do not have permission to access this file.')
    if not intake.supporting_file:
        return get_object_or_404(IntakeResponse, id=0)

    response = FileResponse(
        intake.supporting_file.open('rb'),
        as_attachment=True,
        filename=Path(intake.supporting_file.name).name,
    )
    response['X-Content-Type-Options'] = 'nosniff'
    return response
