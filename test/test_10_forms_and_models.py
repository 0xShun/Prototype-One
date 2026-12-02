from django.test import TestCase
from django.core.files.uploadedfile import SimpleUploadedFile

from accounts.forms import StudentRegistrationForm
from intake.forms import IntakeResponseForm
from intake.constants import CURRENT_SURVEY_VERSION, LEGACY_SURVEY_VERSION
from intake.models import IntakeResponse
from intake.model_service import predict_support_signal
from intake.models import IntakeResponse, Result
from model_prototype.train_studentsense_model import FEATURE_NAMES, QUESTION_NAMES, survey_label
from recommendations.models import Recommendation

from .helpers import create_result_for_student, create_student


class RegistrationFormTests(TestCase):
    def test_registration_form_validates_required_student_fields(self):
        form = StudentRegistrationForm(
            data={
                'username': 'newstudent',
                'email': 'newstudent@example.com',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
                'program': 'STEM',
                'year_level': '11',
            }
        )

        self.assertTrue(form.is_valid())
        user = form.save()
        self.assertEqual(user.username, 'newstudent')
        self.assertEqual(user.studentprofile.program, 'STEM')

    def test_registration_form_requires_profile_fields(self):
        form = StudentRegistrationForm(
            data={
                'username': 'missingprofile',
                'email': 'missingprofile@example.com',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn('year_level', form.errors)

    def test_grade_and_strand_validation(self):
        base = {
            'username': 'newstudent',
            'email': 'newstudent@example.com',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
        }
        for grade in ('7', '8', '9', '10'):
            form = StudentRegistrationForm({**base, 'year_level': grade, 'program': 'STEM'})
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.cleaned_data['program'], '')
        for grade in ('11', '12'):
            for strand in ('STEM', 'GAS', 'ABM', 'HUMSS', 'TVL'):
                form = StudentRegistrationForm({**base, 'year_level': grade, 'program': strand})
                self.assertTrue(form.is_valid(), form.errors)
            form = StudentRegistrationForm({**base, 'year_level': grade})
            self.assertFalse(form.is_valid())
            self.assertIn('program', form.errors)
        for grade, strand in (('6', ''), ('13', ''), ('11', 'invalid')):
            form = StudentRegistrationForm({**base, 'year_level': grade, 'program': strand})
            self.assertFalse(form.is_valid())


class IntakeFormTests(TestCase):
    def test_new_intake_has_no_preselected_answers_but_keeps_saved_draft_values(self):
        form = IntakeResponseForm()
        self.assertTrue(all(form[f'q{index}'].value() is None for index in range(1, 23)))

        draft_form = IntakeResponseForm(initial={'q1': '4'})
        self.assertEqual(draft_form['q1'].value(), '4')
        self.assertIsNone(draft_form['q2'].value())

    def test_intake_form_uses_one_to_five_likert_choices(self):
        form = IntakeResponseForm()

        expected_choices = [
            ('1', '1 - Never'),
            ('2', '2 - Rarely'),
            ('3', '3 - Sometimes'),
            ('4', '4 - Often'),
            ('5', '5 - Very often'),
        ]
        for index in range(1, 23):
            self.assertEqual(list(form.fields[f'q{index}'].widget.choices), expected_choices)

    def test_intake_form_includes_expanded_fields(self):
        form = IntakeResponseForm()

        self.assertEqual(
            list(form.fields.keys()),
            [
                *[f'q{i}' for i in range(1, 23)],
                'supporting_file',
                'presenting_concern',
            ],
        )

    def test_checkin_uses_the_client_questions_in_four_blocks(self):
        form = IntakeResponseForm()
        blocks = form.survey_blocks
        self.assertEqual([len(fields) for _, _, fields in blocks], [7, 5, 6, 4])
        self.assertEqual(
            [field.label for _, _, fields in blocks for field in fields],
            [
                'Q1. Do you feel worn out at the end of the working day?',
                'Q2. Are you exhausted in the morning at the thought of another day at work?',
                'Q3. Do you feel that every working hour is tiring for you?',
                'Q4. Do you have enough energy for family and friends during leisure time?',
                'Q5. Are your studies emotionally exhausting?',
                'Q6. Do your studies frustrate you?',
                'Q7. Do you feel burnout because of your studies?',
                'Q8. How often do you feel overwhelmed by the amount of homework given?',
                'Q9. How often do you feel you lack enough time to prepare for exams?',
                'Q10. How often do you struggle to keep up with your weekly study workload?',
                'Q11. How often do you feel extreme pressure regarding your grades?',
                'Q12. How often does your class schedule make you feel overwhelmed?',
                'Q13. I spend more time on social media than I intend to.',
                'Q14. I feel anxious or restless when I cannot check my notifications.',
                'Q15. I have tried to cut down my social media use but failed.',
                'Q16. I neglect my hobbies or school activities to spend time on social media.',
                'Q17. I lose sleep because I am scrolling on social media late at night.',
                'Q18. My school performance or study habits have suffered because of social media.',
                'Q19. How often do you get less than 6 hours of sleep on a school night?',
                'Q20. How often do you have trouble falling asleep within 30 minutes of going to bed?',
                'Q21. How often do you wake up in the middle of the night and struggle to fall back asleep?',
                'Q22. How often do you use your phone or computer while lying in bed immediately before going to sleep?',
            ],
        )
        self.assertEqual(len(form.fields), 24)
        self.assertEqual(
            form.fields['q22'].label,
            'Q22. How often do you use your phone or computer while lying in bed immediately before going to sleep?',
        )

    def test_new_questionnaire_versions_reverse_score_positive_burnout_item(self):
        low_energy = IntakeResponse(survey_version=CURRENT_SURVEY_VERSION, **{
            f'q{i}': 1 for i in range(1, 23)
        })
        high_energy = IntakeResponse(survey_version=CURRENT_SURVEY_VERSION, **{
            **{f'q{i}': 1 for i in range(1, 23)},
            'q4': 5,
        })
        self.assertEqual(low_energy.academic_burnout_score, 11)
        self.assertEqual(high_energy.academic_burnout_score, 7)
        self.assertEqual(low_energy.survey_block_maxima['academic_burnout'], 35)
        self.assertEqual(low_energy.survey_total_score, 11 + 5 + 6 + 4)

    def test_legacy_questionnaire_scores_keep_their_original_ranges(self):
        response = IntakeResponse(survey_version=LEGACY_SURVEY_VERSION, **{
            f'q{i}': 5 for i in range(1, 23)
        })
        self.assertEqual(response.academic_burnout_score, 25)
        self.assertEqual(response.academic_stress_score, 25)
        self.assertEqual(response.social_media_score, 30)
        self.assertEqual(response.sleep_patterns_score, 20)
        self.assertEqual(response.survey_total_score, 100)

    def test_generated_model_training_targets_match_new_questionnaire(self):
        self.assertEqual(QUESTION_NAMES, [f'q{i}' for i in range(1, 23)])
        self.assertEqual(FEATURE_NAMES, [
            'academic_burnout_score',
            'academic_stress_score',
            'social_media_score',
            'sleep_patterns_score',
        ])
        responses_with_low_leisure_energy = [1] * 22
        responses_with_low_leisure_energy[0:3] = [4, 4, 4]
        responses_with_low_leisure_energy[4:7] = [4, 4, 4]
        responses_with_high_leisure_energy = responses_with_low_leisure_energy.copy()
        responses_with_low_leisure_energy[3] = 1
        responses_with_high_leisure_energy[3] = 5

        self.assertEqual(survey_label(responses_with_low_leisure_energy), 'Moderate')
        self.assertEqual(survey_label(responses_with_high_leisure_energy), 'Low')

    def test_current_model_matches_result_for_single_high_burnout_block(self):
        response = IntakeResponse(survey_version=CURRENT_SURVEY_VERSION, **{
            **{f'q{i}': 1 for i in range(1, 23)},
            **{f'q{i}': 4 for i in (1, 2, 3, 5, 6, 7)},
            'q4': 1,
        })

        self.assertEqual(survey_label([
            getattr(response, f'q{i}') for i in range(1, 23)
        ]), 'Moderate')
        self.assertEqual(predict_support_signal(response)['label'], 'Moderate')

    def test_current_model_signal_uses_the_versioned_22_item_artifact(self):
        response = IntakeResponse(survey_version=CURRENT_SURVEY_VERSION, **{
            f'q{i}': 5 for i in range(1, 23)
        })
        prediction = predict_support_signal(response)
        self.assertEqual(prediction['label'], 'High')
        self.assertEqual(set(prediction['probabilities']), {'Low', 'Moderate', 'High'})
        self.assertTrue(any('/35)' in factor for factor in prediction['factors']))

        low_response = IntakeResponse(survey_version=CURRENT_SURVEY_VERSION, **{
            f'q{i}': 1 for i in range(1, 23)
        })
        self.assertEqual(predict_support_signal(low_response)['label'], 'Low')

    def test_intake_form_accepts_allowed_supporting_file(self):
        form = IntakeResponseForm(files={
            'supporting_file': SimpleUploadedFile(
                'support-notes.pdf', b'%PDF-1.4 test', content_type='application/pdf'
            ),
        })

        self.assertNotIn('supporting_file', form.errors)

    def test_intake_form_accepts_jpg_and_png_supporting_files(self):
        for filename, content_type in [('photo.jpg', 'image/jpeg'), ('photo.png', 'image/png')]:
            form = IntakeResponseForm(files={
                'supporting_file': SimpleUploadedFile(filename, b'image', content_type=content_type),
            })

            self.assertNotIn('supporting_file', form.errors)

    def test_intake_form_rejects_disallowed_supporting_file(self):
        form = IntakeResponseForm(files={
            'supporting_file': SimpleUploadedFile(
                'unsafe.exe', b'MZ', content_type='application/x-msdownload'
            ),
        })

        self.assertIn('supporting_file', form.errors)


class ModelTests(TestCase):
    def test_string_representations_are_clear(self):
        student = create_student('stringstudent')
        intake, result = create_result_for_student(student, stress_level='Moderate')
        recommendation = Recommendation.objects.filter(result=result).first()

        self.assertEqual(str(intake), 'Intake for stringstudent')
        self.assertEqual(str(result), 'Moderate result')
        self.assertEqual(str(recommendation), recommendation.factor_name)

    def test_result_is_linked_to_intake_and_recommendations(self):
        student = create_student('linkedstudent')
        intake, result = create_result_for_student(student, stress_level='High', factor_names=['workload', 'sleep'])

        self.assertEqual(IntakeResponse.objects.get(pk=intake.pk).result.pk, result.pk)
        self.assertEqual(result.recommendations.count(), 2)

    def test_expanded_intake_fields_have_expected_defaults(self):
        student = create_student('defaultfieldstudent')
        intake, _ = create_result_for_student(student, stress_level='Moderate')

        self.assertGreaterEqual(intake.deadline_pressure, 1)
        self.assertGreaterEqual(intake.class_load, 1)
        self.assertGreaterEqual(intake.mood_energy, 1)
        self.assertGreaterEqual(intake.exercise_minutes, 0)
        self.assertGreaterEqual(intake.sleep_consistency, 1)
