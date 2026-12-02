import json
import tempfile
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from intake.models import IntakeDraft, IntakeResponse, Result
from counselor.models import ContactMessage, StudentContactRequest
from accounts.models import UserNotification
from intake.views import (
    _generate_survey_result,
    _support_level_for_bands,
    _survey_band,
)
from recommendations.shap_service import (
    exact_shapley_values,
    support_factor_shap_values,
)

from .helpers import create_counselor, create_result_for_student, create_student


class IntakeFlowTests(TestCase):
    def setUp(self):
        self.student = create_student('intakestudent')

    def test_student_can_submit_intake_and_create_result_pipeline(self):
        self.client.login(username='intakestudent', password='StrongPass123!')
        response = self.client.post(
            reverse('intake:create'),
            {f'q{i}': 5 for i in range(1, 23)},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(IntakeResponse.objects.filter(student=self.student).count(), 1)
        result = Result.objects.get(intake_response__student=self.student)
        self.assertEqual(result.intake_response.survey_version, 2)
        self.assertEqual(result.intake_response.academic_burnout_score, 31)
        self.assertIn(result.stress_level, {'Low', 'Moderate', 'High'})
        self.assertGreater(result.recommendations.count(), 0)
        self.assertEqual(result.stress_level, 'High')
        if result.stress_level == 'High':
            urgent_request = StudentContactRequest.objects.get(student=self.student)
            self.assertEqual(urgent_request.priority, StudentContactRequest.Priority.URGENT)
            self.assertTrue(urgent_request.initiated_by_system)
            self.assertEqual(urgent_request.messages.first().sender, ContactMessage.Sender.SYSTEM)
            self.assertTrue(UserNotification.objects.filter(recipient=self.student, kind=UserNotification.Kind.URGENT_HELP).exists())

    def test_wellbeing_check_ignores_uploaded_supporting_files(self):
        self.client.force_login(self.student)
        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            response = self.client.post(
                reverse('intake:create'),
                {
                    **{f'q{i}': 3 for i in range(1, 23)},
                    'supporting_file': SimpleUploadedFile(
                        'support-notes.pdf',
                        b'%PDF-1.4 test',
                        content_type='application/pdf',
                    ),
                },
            )

        self.assertEqual(response.status_code, 302)
        intake = IntakeResponse.objects.get(student=self.student)
        self.assertFalse(intake.supporting_file)

    def test_new_high_result_returns_reviewed_conversation_to_dashboard(self):
        counselor = create_counselor('highfollowup')
        thread = StudentContactRequest.objects.create(
            student=self.student,
            assigned_counselor=counselor,
            is_general_chat=True,
            priority=StudentContactRequest.Priority.URGENT,
            dashboard_reviewed_at=timezone.now(),
            message='Previous follow-up',
        )
        self.client.force_login(self.student)
        with patch('intake.views.random.choice', return_value=counselor):
            self.client.post(reverse('intake:create'), {f'q{i}': 5 for i in range(1, 23)})
        thread.refresh_from_db()
        self.assertIsNone(thread.dashboard_reviewed_at)
        self.assertTrue(UserNotification.objects.filter(recipient=counselor, kind=UserNotification.Kind.URGENT_HELP).exists())
        self.assertEqual(UserNotification.objects.filter(
            recipient=self.student, kind=UserNotification.Kind.URGENT_HELP,
            target_url=reverse('counselor:messages_home'),
        ).count(), 1)
        result_response = self.client.get(reverse('intake:result'))
        self.assertContains(result_response, 'The counseling team was notified.')
        self.client.force_login(counselor)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertIn(thread, response.context['urgent_requests'])

    def test_high_result_creates_unassigned_request_without_counselors(self):
        get_user_model().objects.filter(studentprofile__is_counselor=True).delete()
        self.client.force_login(self.student)
        self.client.post(reverse('intake:create'), {f'q{i}': 5 for i in range(1, 23)})
        thread = StudentContactRequest.objects.get(student=self.student)
        self.assertIsNone(thread.assigned_counselor)
        notifications = UserNotification.objects.filter(
            recipient=self.student, kind=UserNotification.Kind.URGENT_HELP,
        )
        self.assertEqual(notifications.count(), 1)
        self.assertEqual(
            notifications.get().target_url,
            f'{reverse("counselor:contact_request")}?request_id={thread.pk}',
        )
        self.assertIn('No counselor is currently available', notifications.get().body)
        result_response = self.client.get(reverse('intake:result'))
        self.assertNotContains(result_response, 'The counseling team was notified.')
        self.assertContains(result_response, 'No counselor is currently assigned')
        self.assertEqual(thread.priority, StudentContactRequest.Priority.URGENT)
        self.assertEqual(thread.messages.get().sender, ContactMessage.Sender.SYSTEM)

    def test_result_band_is_based_on_survey_blocks(self):
        intake, _ = create_result_for_student(self.student, stress_level='High')
        intake.survey_version = 2
        for i in range(1, 23):
            setattr(intake, f'q{i}', 1)
        intake.save()

        low_result = _generate_survey_result(intake)

        self.assertEqual(low_result[0], 'Low')

        for i in range(1, 23):
            setattr(intake, f'q{i}', 5)
        intake.save()

        high_result = _generate_survey_result(intake)

        self.assertEqual(high_result[0], 'High')

    def test_result_page_shows_latest_result_only(self):
        create_result_for_student(self.student, stress_level='Low', days_ago=4)
        create_result_for_student(self.student, stress_level='High', days_ago=1)
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:result'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<span class="result-badge result-badge--high">High</span>', html=True)
        self.assertContains(response, 'Request urgent help')

    def test_result_page_uses_status_color_for_low_result_without_urgent_action(self):
        create_result_for_student(self.student, stress_level='Low')
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:result'))

        self.assertContains(response, '<span class="result-badge result-badge--low">Low</span>', html=True)
        self.assertNotContains(response, 'Your result was flagged for prompt support follow-up.')

    def test_result_page_shows_model_signal_separately_from_survey_result(self):
        intake, _ = create_result_for_student(self.student, stress_level='Moderate')
        intake.survey_version = 2
        intake.save(update_fields=['survey_version'])
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:result'))

        self.assertContains(response, 'Wellbeing Check area scores')
        self.assertContains(response, 'Possible next support level')
        self.assertContains(response, 'Complete at least 2 Wellbeing Checks to see an estimated result')
        self.assertNotContains(response, 'Initial model support signal')

    def test_new_result_chart_uses_current_version_block_maxima(self):
        intake, _ = create_result_for_student(self.student, stress_level='High')
        intake.survey_version = 2
        intake.save(update_fields=['survey_version'])
        self.client.force_login(self.student)
        response = self.client.get(reverse('intake:result'))

        self.assertEqual(response.status_code, 200)
        burnout = response.context['result_area_chart']['factors'][0]
        self.assertAlmostEqual(burnout['average'], intake.academic_burnout_score / 7)
        self.assertContains(response, 'Academic burnout')
        self.assertNotContains(
            response,
            f'Academic burnout: {intake.academic_burnout_score}/35',
        )
        self.assertContains(response, 'Possible next support level')
        self.assertContains(response, 'Complete at least 2 Wellbeing Checks to see an estimated result')

    def test_result_page_renders_area_chart_with_average_scores_on_five_point_scale(self):
        intake, _ = create_result_for_student(self.student, stress_level='Moderate')
        intake.survey_version = 2
        for question_number in range(1, 23):
            setattr(intake, f'q{question_number}', 3)
        for question_number in (1, 2, 3, 5, 6, 7):
            setattr(intake, f'q{question_number}', 4)
        intake.q4 = 2
        for question_number in range(8, 13):
            setattr(intake, f'q{question_number}', 2)
        for question_number in range(13, 19):
            setattr(intake, f'q{question_number}', 3)
        for question_number in range(19, 23):
            setattr(intake, f'q{question_number}', 5)
        intake.save()
        self.client.force_login(self.student)

        response = self.client.get(reverse('intake:result'))

        self.assertEqual(response.status_code, 200)
        chart = response.context['result_area_chart']
        self.assertEqual(
            [factor['average'] for factor in chart['factors']],
            [4.0, 2.0, 3.0, 5.0],
        )
        self.assertEqual(chart['line_path'], 'M 60 73.0 L 155 139.0 L 250 106.0 L 345 40.0')
        self.assertContains(response, 'result-score-chart__area')
        self.assertContains(response, 'Average response per question (1–5)')
        self.assertNotContains(response, 'Academic burnout: 28/35')
        self.assertContains(response, 'class="result-recommendations"')

    def test_exact_shapley_values_share_interaction_and_add_up(self):
        background = {
            'burnout': (('Low', 0.5), ('High', 0.5)),
            'workload': (('Low', 0.5), ('High', 0.5)),
        }
        shap_values = exact_shapley_values(
            {'burnout': 'High', 'workload': 'High'},
            background,
            lambda values: 'High'
            if all(value == 'High' for value in values.values())
            else 'Low',
        )

        self.assertAlmostEqual(shap_values['burnout'], 0.375)
        self.assertAlmostEqual(shap_values['workload'], 0.375)
        self.assertAlmostEqual(sum(shap_values.values()), 0.75)

    def test_multiple_checkins_match_expected_levels_graph_and_shap_selected_tips(self):
        self.client.force_login(self.student)
        scenarios = (
            (
                'Low',
                1,
                [11 / 7, 1.0, 1.0, 1.0],
                'M 60 153.1 L 155 172.0 L 250 172.0 L 345 172.0',
            ),
            (
                'Moderate',
                3,
                [3.0, 3.0, 3.0, 3.0],
                'M 60 106.0 L 155 106.0 L 250 106.0 L 345 106.0',
            ),
            (
                'High',
                5,
                [31 / 7, 5.0, 5.0, 5.0],
                'M 60 58.9 L 155 40.0 L 250 40.0 L 345 40.0',
            ),
        )
        suggestions_by_level = {}

        for expected_level, answer, expected_averages, expected_line in scenarios:
            response = self.client.post(
                reverse('intake:create'),
                {f'q{i}': answer for i in range(1, 23)},
            )
            self.assertEqual(response.status_code, 302)

            result = Result.objects.filter(
                intake_response__student=self.student,
            ).latest('created_at')
            self.assertEqual(result.stress_level, expected_level)
            self.assertEqual(result.intake_response.survey_version, 2)

            result_page = self.client.get(reverse('intake:result'))
            chart = result_page.context['result_area_chart']
            for factor, expected_average in zip(chart['factors'], expected_averages):
                self.assertAlmostEqual(factor['average'], expected_average)
            self.assertEqual(chart['line_path'], expected_line)

            suggestions = {}
            for item in result_page.context['recommendations']:
                suggestions.setdefault(item.factor_name, []).append(item.tip_text)
            self.assertEqual(
                sum(len(tips) for tips in suggestions.values()),
                len(suggestions) * 3,
            )
            if expected_level != 'Low':
                _, elevated_factors, _, bands = _generate_survey_result(
                    result.intake_response
                )
                shap_values = support_factor_shap_values(
                    bands,
                    {
                        'academic burnout': 7,
                        'academic stress and workload': 5,
                        'social media usage': 6,
                        'sleep patterns and habits': 4,
                    },
                    _survey_band,
                    _support_level_for_bands,
                )
                expected_recommendation_factors = sorted(
                    (
                        factor for factor in elevated_factors
                        if shap_values[factor] > 1e-12
                    ),
                    key=shap_values.__getitem__,
                    reverse=True,
                )
                self.assertEqual(list(suggestions), expected_recommendation_factors)
                self.assertTrue(suggestions)
                self.assertEqual(
                    set(suggestions),
                    set(expected_recommendation_factors),
                )
                self.assertTrue(all(
                    len(tips) == 3 and len(set(tips)) == 3
                    for tips in suggestions.values()
                ))
                for factor, tips in suggestions.items():
                    self.assertContains(
                        result_page,
                        f'<h4>{factor.title()}</h4>',
                        html=True,
                    )
                    for tip in tips:
                        self.assertContains(result_page, tip)
                suggestions_by_level[expected_level] = suggestions
            else:
                self.assertEqual(suggestions, {})

        self.assertTrue(suggestions_by_level['Moderate'])
        self.assertTrue(suggestions_by_level['High'])

    def test_analytics_does_not_compare_scores_across_questionnaire_versions(self):
        create_result_for_student(self.student, stress_level='Low', days_ago=3)
        latest, _ = create_result_for_student(self.student, stress_level='Moderate')
        latest.survey_version = 2
        latest.save(update_fields=['survey_version'])
        self.client.force_login(self.student)

        response = self.client.get(reverse('intake:analytics'))

        self.assertEqual(response.status_code, 200)
        burnout = next(factor for factor in response.context['factors'] if factor['label'] == 'Academic burnout')
        self.assertEqual(burnout['maximum'], 35)
        self.assertIsNone(burnout['change'])
        self.assertFalse(response.context['model_history_available'])
        self.assertContains(
            response,
            'Complete at least 2 Wellbeing Checks with this questionnaire version to see an estimated result.',
        )

    def test_result_page_shows_next_level_model_without_replacing_current_result(self):
        first, _ = create_result_for_student(self.student, stress_level='Low', days_ago=7)
        first.survey_version = 2
        first.save(update_fields=['survey_version'])
        latest, _ = create_result_for_student(self.student, stress_level='Moderate')
        latest.survey_version = 2
        latest.save(update_fields=['survey_version'])
        self.client.login(username='intakestudent', password='StrongPass123!')
        prediction = SimpleNamespace(
            label='High',
            probabilities={'Low': 0.1, 'Moderate': 0.2, 'High': 0.7},
            warning='Experimental next-check-in estimate.',
        )

        with patch(
            'model_prototype.predict_multinomial_support.predict',
            return_value=prediction,
        ) as predict:
            response = self.client.get(reverse('intake:result'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Possible next support level')
        self.assertNotContains(response, 'Experimental next-check-in estimate.')
        self.assertContains(
            response,
            '<span class="result-badge result-badge--moderate">Moderate</span>',
            html=True,
        )
        self.assertContains(
            response,
            '<span class="result-badge result-badge--high">High</span>',
            html=True,
        )
        self.assertNotContains(response, 'Your result was flagged for prompt support follow-up.')
        self.assertEqual(response.context['model_prediction'].label, 'High')
        model_history = predict.call_args.args[0]
        self.assertEqual(len(model_history), 2)
        self.assertTrue(all(item.intake_response.survey_version == 2 for item in model_history))

    def test_result_page_reports_missing_next_level_model_after_two_checkins(self):
        first, _ = create_result_for_student(self.student, stress_level='Low', days_ago=7)
        first.survey_version = 2
        first.save(update_fields=['survey_version'])
        latest, _ = create_result_for_student(self.student, stress_level='Moderate')
        latest.survey_version = 2
        latest.save(update_fields=['survey_version'])
        self.client.force_login(self.student)

        with patch(
            'model_prototype.predict_multinomial_support.predict',
            side_effect=FileNotFoundError('version-two artifact is not trained'),
        ) as predict:
            response = self.client.get(reverse('intake:result'))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['model_history_available'])
        self.assertTrue(response.context['model_unavailable'])
        self.assertContains(
            response,
            'A trained next-support model for this questionnaire version is not available yet.',
        )
        predict.assert_called_once()

    def test_history_lists_results_oldest_to_newest(self):
        create_result_for_student(self.student, stress_level='Low', days_ago=5)
        create_result_for_student(self.student, stress_level='Moderate', days_ago=3)
        create_result_for_student(self.student, stress_level='High', days_ago=1)
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:history'))

        self.assertEqual(response.status_code, 200)
        results = response.context['results']
        self.assertEqual([result.stress_level for result in results], ['Low', 'Moderate', 'High'])

    def test_history_shows_empty_state_for_new_student(self):
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:history'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No Wellbeing Checks yet. Start your first Wellbeing Check to begin tracking your progress.')

    def test_analytics_handles_missing_offline_model_without_estimate_wording(self):
        create_result_for_student(self.student, stress_level='Low', days_ago=7)
        create_result_for_student(self.student, stress_level='Moderate')
        self.client.login(username='intakestudent', password='StrongPass123!')

        with patch(
            'model_prototype.predict_multinomial_support.predict',
            side_effect=FileNotFoundError('offline model artifact is missing'),
        ):
            response = self.client.get(reverse('intake:analytics'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Possible next support level')
        self.assertContains(
            response,
            'A trained next-support model for this questionnaire version is not available yet.',
        )
        self.assertNotIn('estimate', response.content.decode().lower())

    def test_analytics_hides_the_long_prediction_warning(self):
        first, _ = create_result_for_student(self.student, stress_level='Low', days_ago=7)
        first.survey_version = 2
        first.save(update_fields=['survey_version'])
        latest, _ = create_result_for_student(self.student, stress_level='Moderate')
        latest.survey_version = 2
        latest.save(update_fields=['survey_version'])
        self.client.force_login(self.student)
        prediction = SimpleNamespace(
            label='Moderate',
            percentage_probabilities={'Low': 16.8, 'Moderate': 55.4, 'High': 27.8},
            warning='Experimental estimate from previous check-ins only; non-diagnostic.',
        )

        with patch(
            'model_prototype.predict_multinomial_support.predict',
            return_value=prediction,
        ):
            response = self.client.get(reverse('intake:analytics'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Possible next support level')
        self.assertNotContains(response, 'Experimental estimate from previous check-ins only')

    def test_intake_page_shows_general_soft_prompt_before_any_submission(self):
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:create'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'We recommend completing a Wellbeing Check twice a week.')
        self.assertContains(response, 'You can retake this anytime. Twice-weekly Wellbeing Checks are a good rhythm for tracking changes.')
        self.assertNotContains(response, 'supporting_file')
        self.assertNotContains(response, 'Research behind these questions')

    def test_intake_page_uses_recent_checkin_prompt_after_submission(self):
        create_result_for_student(self.student, stress_level='Moderate', days_ago=3)
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:create'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'We recommend completing a Wellbeing Check twice a week.')
        self.assertNotContains(response, 'supporting_file')
        self.assertContains(response, 'Your last Wellbeing Check was 3 days ago')

    def test_intake_page_no_longer_shows_research_references(self):
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:create'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Research behind these questions')
        self.assertNotContains(response, 'doi.org/10.1111/j.1745-6924.2008.00089.x')

    def test_history_page_shows_general_checkin_standard(self):
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:history'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'We recommend completing a Wellbeing Check twice a week.')

    def test_draft_endpoint_persists_payload_for_logged_in_student(self):
        self.client.login(username='intakestudent', password='StrongPass123!')
        payload = {
            'q1': '4',
            'q2': '3',
        }

        response = self.client.post(
            reverse('intake:drafts'),
            data=json.dumps({'payload': payload}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        draft = IntakeDraft.objects.get(student=self.student)
        self.assertEqual(draft.payload['q1'], '4')
        self.assertEqual(draft.payload['q2'], '3')

    def test_intake_form_restores_saved_draft_on_load(self):
        IntakeDraft.objects.create(student=self.student, payload={
            'q1': '4',
            'q2': '5',
        })
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:create'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="4"')
        self.assertContains(response, 'value="5"')

    def test_intake_page_uses_redesigned_sections_and_guidance(self):
        self.client.login(username='intakestudent', password='StrongPass123!')

        response = self.client.get(reverse('intake:create'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Academic Burnout (CBI-Student Version)')
        self.assertContains(response, 'Academic Stress &amp; Workload (PAS Subset)')
        self.assertContains(response, 'Social Media Usage (SMAS-6)')
        self.assertContains(response, 'Sleep Patterns &amp; Habits (Modified Behavioral Sleep Index)')
        self.assertContains(response, '1 - Never')
        self.assertContains(response, '2 - Rarely')
        self.assertContains(response, '3 - Sometimes')
        self.assertContains(response, '4 - Often')
        self.assertContains(response, '5 - Very often')
        self.assertNotContains(response, 'Use this scale for every question')
        self.assertNotContains(response, '1 = Never / Strongly Disagree')

    def test_student_can_download_own_supporting_file(self):
        intake, _ = create_result_for_student(self.student, stress_level='Moderate')
        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            intake.supporting_file.save('support-notes.pdf', ContentFile(b'%PDF-1.4 test'))
            self.client.login(username='intakestudent', password='StrongPass123!')

            response = self.client.get(reverse('intake:supporting_file_download', args=[intake.id]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertIn('attachment', response['Content-Disposition'])

    def test_student_cannot_download_another_students_supporting_file(self):
        other_student = create_student('otherstudent')
        intake, _ = create_result_for_student(other_student, stress_level='Moderate')
        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            intake.supporting_file.save('support-notes.pdf', ContentFile(b'%PDF-1.4 test'))
            self.client.login(username='intakestudent', password='StrongPass123!')

            response = self.client.get(reverse('intake:supporting_file_download', args=[intake.id]))

        self.assertEqual(response.status_code, 403)
