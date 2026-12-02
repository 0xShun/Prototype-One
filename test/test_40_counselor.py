from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from datetime import datetime, time, timedelta
from io import StringIO
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.apps import apps
from django.db import connection
from counselor.models import CounselorNote
from counselor.models import (
    AppointmentBooking,
    AvailabilityException,
    CounselorAvailability,
    ContactMessage,
    CounselorDigestDelivery,
    CounselorUnavailableTime,
    StudentContactRequest,
    TeacherReferral,
)
from accounts.models import StudentProfile, UserNotification
from intake.models import Result

from .helpers import create_counselor, create_result_for_student, create_student


class CounselorAccessTests(TestCase):
    def setUp(self):
        self.counselor = create_counselor('counselorflow')
        self.high_student = create_student('highstudent', program='CS', year_level='2')
        self.moderate_student = create_student('modstudent', program='Psychology', year_level='1')
        self.low_student = create_student('lowstudent', program='Biology', year_level='3')

        create_result_for_student(self.high_student, stress_level='High', days_ago=1)
        create_result_for_student(self.moderate_student, stress_level='Moderate', days_ago=2)
        create_result_for_student(self.low_student, stress_level='Low', days_ago=3)

    def test_live_message_updates_are_private_and_mark_received_messages_read(self):
        thread = StudentContactRequest.objects.create(student=self.high_student, assigned_counselor=self.counselor, is_general_chat=True, message='Hello')
        first = ContactMessage.objects.create(thread=thread, sender='Student', body='First <message>')
        second = ContactMessage.objects.create(thread=thread, sender='StudentSense', body='System update')
        url = reverse('counselor:message_updates')
        self.assertEqual(self.client.post(url, {'thread': thread.pk, 'after': '0'}).status_code, 401)
        self.client.force_login(self.moderate_student)
        self.assertEqual(self.client.post(url, {'thread': thread.pk, 'after': '0'}).status_code, 403)
        first.refresh_from_db()
        self.assertIsNone(first.read_at)
        self.client.force_login(self.counselor)
        response = self.client.post(url, {'thread': thread.pk, 'after': '0'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.json()['messages']], [first.pk, second.pk])
        self.assertEqual(response.json()['messages'][0]['body'], 'First <message>')
        self.assertEqual(response.json()['unread'], 0)
        first.refresh_from_db()
        self.assertIsNotNone(first.read_at)
        self.assertEqual(self.client.post(url, {'thread': thread.pk, 'after': second.pk}).json()['messages'], [])
        self.assertEqual(self.client.post(url, {'thread': thread.pk, 'after': '-1'}).status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_live_message_list_respects_search_and_unread(self):
        thread = StudentContactRequest.objects.create(student=self.high_student, assigned_counselor=self.counselor, is_general_chat=True, message='Hi')
        ContactMessage.objects.create(thread=thread, sender='Counselor', body='Latest update')
        self.client.force_login(self.high_student)
        response = self.client.post(reverse('counselor:message_updates'), {'list': '1', 'q': self.counselor.username})
        self.assertEqual(response.json()['unread'], 1)
        self.assertIn('Latest update', response.json()['list_html'])
        self.assertIn(self.counselor.username, response.json()['list_html'])
        self.assertNotIn('Latest update', self.client.post(reverse('counselor:message_updates'), {'list': '1', 'q': 'notfound'}).json()['list_html'])

    def test_live_unassigned_request_visible_without_marking_read(self):
        thread = StudentContactRequest.objects.create(student=self.high_student, message='Help')
        message = ContactMessage.objects.create(thread=thread, sender='Student', body='Another message')
        self.client.force_login(self.counselor)
        response = self.client.post(reverse('counselor:message_updates'), {'thread': thread.pk, 'after': '0'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['messages'][0]['body'], 'Another message')
        message.refresh_from_db()
        self.assertIsNone(message.read_at)

    def test_counselor_can_access_dashboard_and_view_only_risk_students(self):
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.get(reverse('counselor:dashboard'))

        self.assertEqual(response.status_code, 200)
        students = response.context['students']
        self.assertEqual(len(students), 2)
        self.assertEqual([row['latest_result'].stress_level for row in students], ['High', 'Moderate'])

    def test_non_counselor_is_blocked_from_dashboard(self):
        self.client.login(username='highstudent', password='StrongPass123!')

        response = self.client.get(reverse('counselor:dashboard'))

        self.assertEqual(response.status_code, 403)

    def test_counselor_can_view_student_detail_history(self):
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.get(reverse('counselor:student_detail', args=[self.high_student.id]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['student'], self.high_student)
        self.assertContains(response, 'Results history')
        self.assertContains(response, 'Recommendations')

    def test_student_can_submit_contact_request(self):
        self.client.login(username='highstudent', password='StrongPass123!')

        response = self.client.post(
            reverse('counselor:contact_request'),
            {'message': 'I would like help planning how to manage workload this week.'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.high_student.contact_requests.count(), 1)
        thread = self.high_student.contact_requests.first()
        self.assertEqual(thread.messages.count(), 1)
        self.assertEqual(thread.messages.first().sender, ContactMessage.Sender.STUDENT)

    def test_counselor_dashboard_does_not_show_unassigned_requests_section(self):
        self.client.login(username='highstudent', password='StrongPass123!')
        self.client.post(
            reverse('counselor:contact_request'),
            {'message': 'Please follow up with me.'},
        )

        self.client.login(username='counselorflow', password='StrongPass123!')
        response = self.client.get(reverse('counselor:dashboard'))

        self.assertContains(response, 'Urgent requests')
        self.assertNotContains(response, 'Unassigned requests')

    def test_counselor_can_update_contact_request_status_and_reply(self):
        self.client.login(username='highstudent', password='StrongPass123!')
        self.client.post(
            reverse('counselor:contact_request'),
            {'message': 'Need help figuring out my schedule.'},
        )
        contact_request = self.high_student.contact_requests.first()

        self.client.login(username='counselorflow', password='StrongPass123!')
        claim_response = self.client.post(
            reverse('counselor:claim_contact_request', args=[contact_request.id]),
        )
        self.assertEqual(claim_response.status_code, 302)
        response = self.client.post(
            reverse('counselor:contact_request_detail', args=[contact_request.id]),
            {
                'body': 'I reviewed your request and will follow up tomorrow.',
            },
        )

        self.assertEqual(response.status_code, 302)
        contact_request.refresh_from_db()
        self.assertEqual(contact_request.status, 'In progress')
        self.assertEqual(contact_request.replied_by, self.counselor)
        self.assertIsNotNone(contact_request.replied_at)
        self.assertEqual(contact_request.messages.count(), 2)
        self.assertEqual(contact_request.messages.last().sender, ContactMessage.Sender.COUNSELOR)

    def test_only_assigned_counselor_can_view_and_reply_to_request(self):
        self.client.login(username='highstudent', password='StrongPass123!')
        self.client.post(reverse('counselor:contact_request'), {'message': 'Please help me.'})
        contact_request = self.high_student.contact_requests.first()
        other_counselor = create_counselor('otherreplycounselor')

        self.client.login(username='counselorflow', password='StrongPass123!')
        self.client.post(reverse('counselor:claim_contact_request', args=[contact_request.id]))

        self.client.login(username=other_counselor.username, password='StrongPass123!')
        detail_response = self.client.get(reverse('counselor:contact_request_detail', args=[contact_request.id]))
        reply_response = self.client.post(
            reverse('counselor:contact_request_detail', args=[contact_request.id]),
            {'body': 'I should not be able to send this.'},
        )

        self.assertEqual(detail_response.status_code, 403)
        self.assertEqual(reply_response.status_code, 403)

    def test_assigned_counselor_can_close_and_student_can_reopen_request(self):
        self.client.login(username='highstudent', password='StrongPass123!')
        self.client.post(reverse('counselor:contact_request'), {'message': 'I need support.'})
        contact_request = self.high_student.contact_requests.first()

        self.client.login(username='counselorflow', password='StrongPass123!')
        self.client.post(reverse('counselor:claim_contact_request', args=[contact_request.id]))
        self.client.post(
            reverse('counselor:contact_request_detail', args=[contact_request.id]),
            {'body': 'I am following up with you.'},
        )
        close_response = self.client.post(reverse('counselor:close_contact_request', args=[contact_request.id]))
        self.assertEqual(close_response.status_code, 302)
        contact_request.refresh_from_db()
        self.assertEqual(contact_request.status, 'Closed')
        assigned_counselor_id = contact_request.assigned_counselor_id

        self.client.login(username='highstudent', password='StrongPass123!')
        reply_response = self.client.post(
            reverse('counselor:student_reply', args=[contact_request.id]),
            {'message': 'I have more information to share.'},
        )

        self.assertEqual(reply_response.status_code, 302)
        contact_request.refresh_from_db()
        self.assertEqual(contact_request.status, 'Open')
        self.assertEqual(contact_request.assigned_counselor_id, assigned_counselor_id)
        self.assertEqual(contact_request.messages.count(), 3)

    def test_second_counselor_cannot_claim_assigned_request(self):
        self.client.login(username='highstudent', password='StrongPass123!')
        self.client.post(reverse('counselor:contact_request'), {'message': 'Please assign me.'})
        contact_request = self.high_student.contact_requests.first()
        other_counselor = create_counselor('secondclaimcounselor')

        self.client.login(username='counselorflow', password='StrongPass123!')
        first_claim = self.client.post(reverse('counselor:claim_contact_request', args=[contact_request.id]))
        self.client.login(username=other_counselor.username, password='StrongPass123!')
        second_claim = self.client.post(reverse('counselor:claim_contact_request', args=[contact_request.id]))

        self.assertEqual(first_claim.status_code, 302)
        self.assertEqual(second_claim.status_code, 404)
        contact_request.refresh_from_db()
        self.assertEqual(contact_request.assigned_counselor, self.counselor)

    def test_student_can_see_counselor_reply_and_status(self):
        self.client.login(username='highstudent', password='StrongPass123!')
        self.client.post(
            reverse('counselor:contact_request'),
            {'message': 'Need help figuring out my schedule.'},
        )
        contact_request = self.high_student.contact_requests.first()

        contact_request.status = 'Closed'
        contact_request.replied_by = self.counselor
        contact_request.save()
        ContactMessage.objects.create(
            thread=contact_request,
            sender=ContactMessage.Sender.COUNSELOR,
            body='Thanks for reaching out. Please check your email for next steps.',
        )

        response = self.client.get(reverse('counselor:contact_request'))

        self.assertContains(response, 'chat-room__messages')
        self.assertContains(response, 'Thanks for reaching out. Please check your email for next steps.')

    def test_counselor_can_add_notes_to_student_detail(self):
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.post(
            reverse('counselor:student_detail', args=[self.high_student.id]),
            {'note': 'Student should be contacted this week about workload and sleep.'},
        )

        self.assertEqual(response.status_code, 302)
        note = CounselorNote.objects.get(student=self.high_student)
        self.assertEqual(note.counselor, self.counselor)
        self.assertIn('workload and sleep', note.note)

    def test_counselor_notes_appear_on_student_detail(self):
        CounselorNote.objects.create(
            student=self.high_student,
            counselor=self.counselor,
            note='Schedule follow-up after midterms.',
        )
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.get(reverse('counselor:student_detail', args=[self.high_student.id]))

        self.assertContains(response, 'Schedule follow-up after midterms.')

    def test_student_cannot_access_another_student_detail(self):
        self.client.login(username='highstudent', password='StrongPass123!')

        response = self.client.get(reverse('counselor:student_detail', args=[self.moderate_student.id]))

        self.assertEqual(response.status_code, 403)

    def test_dashboard_excludes_counselors(self):
        second_counselor = create_counselor('secondcounselor')
        create_result_for_student(second_counselor, stress_level='High', days_ago=1)
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.get(reverse('counselor:dashboard'))
        students = response.context['students']

        self.assertNotIn(second_counselor, [row['user'] for row in students])

    def test_students_are_blocked_from_posting_counselor_notes(self):
        self.client.login(username='highstudent', password='StrongPass123!')

        response = self.client.post(
            reverse('counselor:student_detail', args=[self.moderate_student.id]),
            {'note': 'This should not be allowed.'},
        )

        self.assertEqual(response.status_code, 403)

    def test_counselor_can_archive_student_result(self):
        result = self.high_student.intakes.first().result
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.post(reverse('counselor:archive_result', args=[result.id]))

        self.assertEqual(response.status_code, 302)
        result.refresh_from_db()
        self.assertEqual(result.archived_by, self.counselor)
        self.assertIsNotNone(result.archived_at)

    def test_archive_page_lists_only_results_archived_by_current_counselor(self):
        result = self.high_student.intakes.first().result
        result.archived_at = timezone.now()
        result.archived_by = self.counselor
        result.save(update_fields=['archived_at', 'archived_by'])
        other_counselor = create_counselor('archiveother')
        other_result = self.moderate_student.intakes.first().result
        other_result.archived_at = timezone.now()
        other_result.archived_by = other_counselor
        other_result.save(update_fields=['archived_at', 'archived_by'])
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.get(reverse('counselor:archive'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Archived by counselorflow')
        self.assertNotContains(response, 'Archived by archiveother')

    def test_archived_result_can_be_restored_by_archiving_counselor(self):
        result = self.high_student.intakes.first().result
        result.archived_at = timezone.now()
        result.archived_by = self.counselor
        result.save(update_fields=['archived_at', 'archived_by'])
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.post(reverse('counselor:restore_result', args=[result.id]))

        self.assertEqual(response.status_code, 302)
        result.refresh_from_db()
        self.assertIsNone(result.archived_at)
        self.assertIsNone(result.archived_by)

    def test_archived_result_cannot_be_deleted_by_another_counselor(self):
        result = self.high_student.intakes.first().result
        result.archived_at = timezone.now()
        result.archived_by = self.counselor
        result.save(update_fields=['archived_at', 'archived_by'])
        other_counselor = create_counselor('deleteother')
        self.client.login(username=other_counselor.username, password='StrongPass123!')

        response = self.client.post(reverse('counselor:delete_archived_result', args=[result.id]))

        self.assertEqual(response.status_code, 404)
        self.assertTrue(Result.objects.filter(id=result.id).exists())

    def test_archived_result_can_be_permanently_deleted_by_archiving_counselor(self):
        result = self.high_student.intakes.first().result
        result.archived_at = timezone.now()
        result.archived_by = self.counselor
        result.save(update_fields=['archived_at', 'archived_by'])
        result_id = result.id
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.post(reverse('counselor:delete_archived_result', args=[result_id]))

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Result.objects.filter(id=result_id).exists())

    def test_counselor_cannot_archive_counselor_result(self):
        counselor_result = create_result_for_student(self.counselor, stress_level='High')[1]
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.post(reverse('counselor:archive_result', args=[counselor_result.id]))

        self.assertEqual(response.status_code, 404)

    def test_counselor_cannot_submit_student_contact_request(self):
        self.client.login(username='counselorflow', password='StrongPass123!')

        response = self.client.post(
            reverse('counselor:contact_request'),
            {'message': 'This should not be allowed.'},
        )

        self.assertEqual(response.status_code, 403)

    def test_counselor_can_access_contact_request_detail(self):
        self.client.login(username='highstudent', password='StrongPass123!')
        self.client.post(
            reverse('counselor:contact_request'),
            {'message': 'Need help with workload.'},
        )
        contact_request = self.high_student.contact_requests.first()

        self.client.login(username='counselorflow', password='StrongPass123!')
        response = self.client.get(reverse('counselor:contact_request_detail', args=[contact_request.id]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Need help with workload.')
        self.assertContains(response, 'Open')

    def test_user_without_student_profile_can_access_contact_request_page(self):
        User = get_user_model()
        user = User.objects.create_user(username='profileless', password='StrongPass123!')
        self.client.login(username='profileless', password='StrongPass123!')

        response = self.client.get(reverse('counselor:contact_request'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'chat-room__messages--empty')

    def make_approved_teacher(self, username='schoolteacher'):
        teacher = get_user_model().objects.create_user(
            username=username,
            email=f'{username}@example.com',
            password='StrongPass123!',
            first_name='School',
            last_name='Teacher',
        )
        StudentProfile.objects.create(
            user=teacher,
            program='Guidance Office',
            phone_number='+639171234567',
            is_teacher=True,
            is_teacher_approved=True,
            email_verified_at=timezone.now(),
        )
        return teacher

    def test_teacher_referral_notifies_student_without_exposing_reason(self):
        teacher = self.make_approved_teacher()
        referral_reason = 'Student shared a private concern about family pressure.'
        self.client.login(username=teacher.username, password='StrongPass123!')

        response = self.client.post(reverse('counselor:teacher_referral'), {
            'student': self.high_student.id,
            'reason': referral_reason,
        })

        self.assertEqual(response.status_code, 302)
        referral = TeacherReferral.objects.get(student=self.high_student, teacher=teacher)
        student_notification = UserNotification.objects.get(recipient=self.high_student)
        counselor_notification = UserNotification.objects.get(recipient=self.counselor)
        self.assertEqual(referral.reason, referral_reason)
        self.assertNotIn(referral_reason, student_notification.body)
        self.assertIn('referred', student_notification.body)
        self.assertNotIn(referral_reason, counselor_notification.body)

    def test_invalid_teacher_referral_renders_form_without_side_effects(self):
        teacher = self.make_approved_teacher()
        self.client.login(username=teacher.username, password='StrongPass123!')
        notification_count = UserNotification.objects.count()

        response = self.client.post(reverse('counselor:teacher_referral'), {'student': '', 'reason': ''})

        self.assertEqual(response.status_code, 200)
        self.assertIn('student', response.context['form'].errors)
        self.assertIn('reason', response.context['form'].errors)
        self.assertFalse(TeacherReferral.objects.filter(teacher=teacher).exists())
        self.assertEqual(UserNotification.objects.count(), notification_count)

    def test_teacher_cannot_open_counselor_referral_queue(self):
        teacher = self.make_approved_teacher()
        self.client.login(username=teacher.username, password='StrongPass123!')

        response = self.client.get(reverse('counselor:dashboard'))

        self.assertEqual(response.status_code, 403)

    def test_student_directory_lists_only_approved_teacher_contact(self):
        teacher = self.make_approved_teacher()
        pending = get_user_model().objects.create_user(username='pendingteacher', password='StrongPass123!')
        StudentProfile.objects.create(user=pending, is_teacher=True, phone_number='+639170000000')
        self.client.login(username='highstudent', password='StrongPass123!')

        response = self.client.get(reverse('counselor:teacher_directory'))

        self.assertContains(response, teacher.studentprofile.phone_number)
        self.assertNotContains(response, pending.studentprofile.phone_number)
        self.assertNotContains(response, f'tel:{teacher.studentprofile.phone_number}')

    def test_approved_teacher_can_open_counselor_directory(self):
        teacher = self.make_approved_teacher()
        self.client.login(username=teacher.username, password='StrongPass123!')

        response = self.client.get(reverse('counselor:teacher_directory'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Counselor contacts')
        self.assertContains(response, self.counselor.username)

    def test_urgent_request_creates_priority_and_notifies_all_counselors(self):
        second_counselor = create_counselor('urgentcounselor')
        self.client.login(username='highstudent', password='StrongPass123!')

        response = self.client.post(reverse('counselor:urgent_help'), {'message': 'I need urgent help today.'})

        self.assertEqual(response.status_code, 302)
        urgent_request = self.high_student.contact_requests.get()
        self.assertEqual(urgent_request.priority, StudentContactRequest.Priority.URGENT)
        self.assertTrue(UserNotification.objects.filter(recipient=self.counselor, kind=UserNotification.Kind.URGENT_HELP).exists())
        self.assertTrue(UserNotification.objects.filter(recipient=second_counselor, kind=UserNotification.Kind.URGENT_HELP).exists())
        self.assertTrue(UserNotification.objects.filter(recipient=self.high_student, kind=UserNotification.Kind.URGENT_HELP).exists())
        self.assertIn(f'request_id={urgent_request.id}', response.url)

    def test_dashboard_shows_unreviewed_urgent_requests_owned_by_current_counselor(self):
        other = create_counselor('otherurgent')
        unassigned = StudentContactRequest.objects.create(
            student=self.high_student, priority='Urgent', message='Unassigned urgent request',
        )
        assigned = StudentContactRequest.objects.create(
            student=self.moderate_student, assigned_counselor=self.counselor,
            priority='Urgent', message='Assigned urgent request',
        )
        hidden = StudentContactRequest.objects.create(
            student=self.low_student, assigned_counselor=other,
            priority='Urgent', message='Other counselor request',
        )
        self.client.force_login(self.counselor)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertEqual({r.id for r in response.context['urgent_requests']}, {unassigned.id, assigned.id})
        self.assertNotContains(response, hidden.student.username)

        response = self.client.post(reverse('counselor:open_support_conversation', args=[assigned.id]))
        self.assertRedirects(response, reverse('counselor:contact_request_detail', args=[assigned.id]))
        assigned.refresh_from_db()
        self.assertIsNotNone(assigned.dashboard_reviewed_at)
        self.assertEqual(self.client.post(reverse('counselor:open_support_conversation', args=[hidden.id])).status_code, 404)

    def test_urgent_help_page_renders_form(self):
        self.client.force_login(self.high_student)
        response = self.client.get(reverse('counselor:urgent_help'))
        self.assertContains(response, 'Send urgent request')

    def test_opening_linked_urgent_request_reviews_only_its_result_for_team(self):
        result = self.high_student.intakes.first().result
        thread = StudentContactRequest.objects.create(
            student=self.high_student, assigned_counselor=self.counselor,
            priority='Urgent', message='High check-in', checkin_result=result,
        )
        self.client.force_login(self.counselor)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertIn(thread, response.context['urgent_requests'])
        self.assertIn(result, [item['latest_result'] for item in response.context['students']])
        self.client.post(reverse('counselor:open_support_conversation', args=[thread.id]))
        result.refresh_from_db()
        self.assertEqual(result.support_reviewed_by, self.counselor)
        self.assertIsNone(result.archived_at)
        other = create_counselor('otherreviewer')
        self.client.force_login(other)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertNotIn(result, [item['latest_result'] for item in response.context['students']])
        self.assertTrue(StudentContactRequest.objects.filter(id=thread.id).exists())
        _, newer = create_result_for_student(self.high_student, stress_level='High')
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertIn(newer, [item['latest_result'] for item in response.context['urgent_results']])

    def test_elevated_review_is_shared_without_archiving_and_new_result_returns(self):
        result = self.moderate_student.intakes.first().result
        self.client.force_login(self.counselor)
        self.assertEqual(self.client.get(reverse('counselor:review_support_result', args=[result.id])).status_code, 403)
        response = self.client.post(reverse('counselor:review_support_result', args=[result.id]))
        self.assertRedirects(response, reverse('counselor:dashboard'))
        result.refresh_from_db()
        self.assertIsNone(result.archived_at)
        self.assertEqual(result.support_reviewed_by, self.counselor)
        other = create_counselor('moderateother')
        self.client.force_login(other)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertNotIn(result, [item['latest_result'] for item in response.context['students']])
        _, new_result = create_result_for_student(self.moderate_student, stress_level='Moderate')
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertIn(new_result, [item['latest_result'] for item in response.context['students']])

    def test_existing_unlinked_high_result_opens_conversation_and_is_reviewed(self):
        result = self.high_student.intakes.first().result
        self.client.force_login(self.counselor)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertIn(result, [item['latest_result'] for item in response.context['urgent_results']])
        response = self.client.post(reverse('counselor:review_support_result', args=[result.id]))
        self.assertRedirects(response, reverse('counselor:counselor_conversation', args=[self.high_student.id]))
        result.refresh_from_db()
        self.assertIsNotNone(result.support_reviewed_at)
        self.assertIsNone(result.archived_at)

    def test_unrelated_or_stale_urgent_request_cannot_review_new_result(self):
        old_result = self.high_student.intakes.first().result
        thread = StudentContactRequest.objects.create(
            student=self.high_student, assigned_counselor=self.counselor,
            priority='Urgent', message='Old high check-in', checkin_result=old_result,
        )
        _, new_result = create_result_for_student(self.high_student, stress_level='High')
        self.client.force_login(self.counselor)
        self.client.post(reverse('counselor:open_support_conversation', args=[thread.id]))
        new_result.refresh_from_db()
        self.assertIsNone(new_result.support_reviewed_at)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertIn(new_result, [item['latest_result'] for item in response.context['urgent_results']])

    def test_other_roles_cannot_review_support_results(self):
        result = self.moderate_student.intakes.first().result
        self.client.force_login(self.high_student)
        response = self.client.post(reverse('counselor:review_support_result', args=[result.id]))
        self.assertEqual(response.status_code, 403)
        result.refresh_from_db()
        self.assertIsNone(result.support_reviewed_at)

    def test_high_result_assigned_to_another_counselor_is_omitted_from_dashboard_queue(self):
        result = self.high_student.intakes.first().result
        thread = StudentContactRequest.objects.create(
            student=self.high_student, assigned_counselor=self.counselor,
            priority='Urgent', message='High check-in', checkin_result=result,
        )
        other = create_counselor('assignedother')
        self.client.force_login(other)
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertNotIn(thread, response.context['urgent_requests'])
        self.assertNotIn(result, [item['latest_result'] for item in response.context['urgent_results']])
        self.assertNotIn(result, [item['latest_result'] for item in response.context['students']])
        self.assertNotContains(response, 'Assigned to another counselor')
        self.assertEqual(self.client.get(reverse('counselor:contact_request_detail', args=[thread.id])).status_code, 403)
        self.assertEqual(self.client.post(reverse('counselor:open_support_conversation', args=[thread.id])).status_code, 404)
        self.assertEqual(self.client.post(reverse('counselor:review_support_result', args=[result.id])).status_code, 403)

    def test_existing_checkin_alert_linking_only_uses_latest_matching_result(self):
        result = self.high_student.intakes.first().result
        matching = StudentContactRequest.objects.create(student=self.high_student, priority='Urgent', message='High')
        ContactMessage.objects.create(
            thread=matching, sender=ContactMessage.Sender.SYSTEM,
            body="This student's Wellbeing Check result is high and needs urgent assistance.",
        )
        unrelated = StudentContactRequest.objects.create(student=self.moderate_student, priority='Urgent', message='Help')
        ContactMessage.objects.create(thread=unrelated, sender=ContactMessage.Sender.STUDENT, body='Help')
        migration = import_module('counselor.migrations.0013_studentcontactrequest_checkin_result')
        migration.link_existing_high_checkins(apps, SimpleNamespace(connection=connection))
        matching.refresh_from_db()
        unrelated.refresh_from_db()
        self.assertEqual(matching.checkin_result_id, result.id)
        self.assertIsNone(unrelated.checkin_result_id)

    def test_student_books_whole_slot_and_cancellation_releases_it(self):
        appointment_date = timezone.localdate() + timedelta(days=2)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor,
            weekday=appointment_date.weekday(),
            start_time=time(13, 0),
            end_time=time(14, 0),
            effective_from=timezone.localdate(),
        )
        slot_start = timezone.make_aware(datetime.combine(appointment_date, time(13, 0)))
        self.client.login(username='highstudent', password='StrongPass123!')

        calendar_response = self.client.get(
            reverse('counselor:appointment_calendar'),
            {'counselor_id': self.counselor.id, 'month': appointment_date.strftime('%Y-%m'), 'date': appointment_date.isoformat()},
        )
        self.assertContains(calendar_response, '1:00 PM to 2:00 PM')
        booking_response = self.client.post(reverse('counselor:book_appointment'), {
            'availability_id': rule.id,
            'starts_at': slot_start.isoformat(),
        })
        self.assertEqual(booking_response.status_code, 302)
        booking = AppointmentBooking.objects.get(student=self.high_student)
        self.assertEqual(booking.ends_at - booking.starts_at, timedelta(hours=1))
        conversation = StudentContactRequest.objects.get(
            student=self.high_student,
            assigned_counselor=self.counselor,
        )
        appointment_message = conversation.messages.get(
            sender=ContactMessage.Sender.SYSTEM,
            body__contains='booked an appointment for',
        )
        self.assertIn('highstudent', appointment_message.body)
        self.assertIn('booked an appointment for', appointment_message.body)
        self.assertIn('01:00 PM to 02:00 PM', appointment_message.body)

        self.client.login(username='modstudent', password='StrongPass123!')
        taken_response = self.client.post(reverse('counselor:book_appointment'), {
            'availability_id': rule.id,
            'starts_at': slot_start.isoformat(),
        })
        self.assertEqual(taken_response.status_code, 302)
        self.assertFalse(AppointmentBooking.objects.filter(student=self.moderate_student).exists())

        self.client.login(username='highstudent', password='StrongPass123!')
        cancel_response = self.client.post(reverse('counselor:cancel_appointment', args=[booking.id]))
        self.assertEqual(cancel_response.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.status, AppointmentBooking.Status.CANCELLED)

        self.client.login(username='modstudent', password='StrongPass123!')
        retry_response = self.client.post(reverse('counselor:book_appointment'), {
            'availability_id': rule.id,
            'starts_at': slot_start.isoformat(),
        })
        self.assertEqual(retry_response.status_code, 302)
        self.assertTrue(AppointmentBooking.objects.filter(student=self.moderate_student, status=AppointmentBooking.Status.BOOKED).exists())

    def test_edit_and_delete_booked_recurring_occurrence(self):
        day = timezone.localdate() + timedelta(days=7)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=day.weekday(), start_time=time(13), end_time=time(14),
            effective_from=day,
        )
        starts = timezone.make_aware(datetime.combine(day, time(13)))
        booking = AppointmentBooking.objects.create(
            counselor=self.counselor, student=self.high_student, availability=rule,
            starts_at=starts, ends_at=starts + timedelta(hours=1),
        )
        self.client.force_login(self.counselor)
        url = reverse('counselor:availability_occurrence', args=[rule.pk])
        payload = {'date': day.isoformat(), 'original_start': '13:00:00', 'original_end': '14:00:00',
                   'booking_id': str(booking.pk), 'action': 'edit', 'start_time': '15:00', 'end_time': '16:00'}
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'Booked')
        self.assertEqual(timezone.localtime(booking.starts_at).time(), time(15))
        self.assertNotEqual(booking.availability_id, rule.pk)
        self.assertTrue(AvailabilityException.objects.filter(availability=rule, date=day).exists())
        self.assertTrue(ContactMessage.objects.filter(thread__student=self.high_student, body__contains='It remains booked').exists())
        self.assertTrue(UserNotification.objects.filter(recipient=self.high_student, title='Appointment time changed').exists())
        self.client.force_login(self.high_student)
        self.assertContains(self.client.get(reverse('counselor:student_appointments')), '3:00 PM to 4:00 PM')
        calendar = self.client.get(reverse('counselor:appointment_calendar'), {
            'counselor_id': self.counselor.id, 'month': day.strftime('%Y-%m'), 'date': day.isoformat(),
        })
        self.assertNotContains(calendar, '1:00 PM to 2:00 PM')
        self.assertContains(calendar, '3:00 PM to 4:00 PM')
        next_day = day + timedelta(days=7)
        next_calendar = self.client.get(reverse('counselor:appointment_calendar'), {
            'counselor_id': self.counselor.id, 'month': next_day.strftime('%Y-%m'), 'date': next_day.isoformat(),
        })
        self.assertContains(next_calendar, '1:00 PM to 2:00 PM')
        self.client.force_login(self.counselor)
        changed_rule = booking.availability
        delete = {'date': day.isoformat(), 'original_start': '15:00:00', 'original_end': '16:00:00',
                  'booking_id': str(booking.pk), 'action': 'delete'}
        self.assertEqual(self.client.post(reverse('counselor:availability_occurrence', args=[changed_rule.pk]), delete).status_code, 302)
        booking.refresh_from_db()
        changed_rule.refresh_from_db()
        self.assertEqual(booking.status, 'Cancelled')
        self.assertFalse(changed_rule.is_active)
        self.assertTrue(ContactMessage.objects.filter(thread__student=self.high_student, body__contains='Please book another available slot').exists())
        self.assertTrue(UserNotification.objects.filter(recipient=self.high_student, title='Appointment cancelled').exists())

    def test_slot_edit_rejects_conflict_stale_and_unauthorized_requests(self):
        day = timezone.localdate() + timedelta(days=3)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=day.weekday(), start_time=time(13), end_time=time(14),
            effective_from=day, effective_until=day,
        )
        CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=day.weekday(), start_time=time(15), end_time=time(16),
            effective_from=day, effective_until=day,
        )
        url = reverse('counselor:availability_occurrence', args=[rule.pk])
        payload = {'date': day.isoformat(), 'original_start': '13:00:00', 'original_end': '14:00:00',
                   'booking_id': '', 'action': 'edit', 'start_time': '15:30', 'end_time': '16:30'}
        self.client.force_login(self.counselor)
        self.assertContains(self.client.post(url, payload), 'overlaps another slot')
        self.assertContains(self.client.post(url, {**payload, 'start_time': '17:00', 'end_time': '16:00'}), 'end must be after')
        start = timezone.make_aware(datetime.combine(day, time(13)))
        AppointmentBooking.objects.create(
            counselor=self.counselor, student=self.high_student, availability=rule,
            starts_at=start, ends_at=start + timedelta(hours=1),
        )
        self.assertRedirects(self.client.post(url, {**payload, 'action': 'delete'}), reverse('counselor:availability') + f'?month={day:%Y-%m}&date={day:%Y-%m-%d}')
        rule.refresh_from_db()
        self.assertTrue(rule.is_active)
        self.client.force_login(create_counselor('wrongowner'))
        self.assertEqual(self.client.get(url, {'date': day.isoformat()}).status_code, 404)
        self.client.force_login(self.high_student)
        self.assertEqual(self.client.post(url, payload).status_code, 403)

    def test_unbooked_recurring_occurrence_edit_and_delete(self):
        day = timezone.localdate() + timedelta(days=4)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=day.weekday(), start_time=time(10), end_time=time(11),
            effective_from=day,
        )
        self.client.force_login(self.counselor)
        payload = {'date': day.isoformat(), 'original_start': '10:00:00', 'original_end': '11:00:00',
                   'booking_id': '', 'action': 'edit', 'start_time': '11:00', 'end_time': '12:00'}
        self.client.post(reverse('counselor:availability_occurrence', args=[rule.pk]), payload)
        self.assertTrue(AvailabilityException.objects.filter(availability=rule, date=day).exists())
        new_rule = CounselorAvailability.objects.get(counselor=self.counselor, effective_from=day,
                                                     effective_until=day, start_time=time(11))
        self.assertFalse(UserNotification.objects.filter(title='Appointment time changed').exists())
        self.client.post(reverse('counselor:availability_occurrence', args=[new_rule.pk]), {
            **payload, 'original_start': '11:00:00', 'original_end': '12:00:00', 'action': 'delete',
        })
        new_rule.refresh_from_db()
        self.assertFalse(new_rule.is_active)
        self.client.force_login(self.high_student)
        response = self.client.get(reverse('counselor:appointment_calendar'), {
            'counselor_id': self.counselor.id, 'month': day.strftime('%Y-%m'), 'date': day.isoformat(),
        })
        self.assertNotContains(response, '10:00 AM to 11:00 AM')
        stale = timezone.make_aware(datetime.combine(day, time(10)))
        self.client.post(reverse('counselor:book_appointment'), {'availability_id': rule.pk, 'starts_at': stale.isoformat()})
        self.assertFalse(AppointmentBooking.objects.filter(student=self.high_student).exists())

    def test_upcoming_same_day_booking_can_be_changed_but_not_to_past(self):
        day = timezone.localdate()
        morning = timezone.make_aware(datetime.combine(day, time(8)))
        with patch('django.utils.timezone.now', return_value=morning):
            rule = CounselorAvailability.objects.create(
                counselor=self.counselor, weekday=day.weekday(), start_time=time(13), end_time=time(14),
                effective_from=day, effective_until=day,
            )
            booking = AppointmentBooking.objects.create(
                counselor=self.counselor, student=self.high_student, availability=rule,
                starts_at=timezone.make_aware(datetime.combine(day, time(13))),
                ends_at=timezone.make_aware(datetime.combine(day, time(14))),
            )
            self.client.force_login(self.counselor)
            calendar = self.client.get(reverse('counselor:availability'), {'month': day.strftime('%Y-%m'), 'date': day.isoformat()})
            self.assertContains(calendar, 'Edit or delete')
            payload = {'date': day.isoformat(), 'original_start': '13:00:00', 'original_end': '14:00:00',
                       'booking_id': str(booking.pk), 'action': 'edit', 'start_time': '07:00', 'end_time': '08:00'}
            url = reverse('counselor:availability_occurrence', args=[rule.pk])
            self.assertContains(self.client.post(url, payload), 'Choose a time that has not started yet.')
            self.assertEqual(self.client.post(url, {**payload, 'start_time': '15:00', 'end_time': '16:00'}).status_code, 302)
            booking.refresh_from_db()
            self.assertEqual(timezone.localtime(booking.starts_at).time(), time(15))

    def test_same_day_appointment_is_not_bookable(self):
        appointment_date = timezone.localdate()
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor,
            weekday=appointment_date.weekday(),
            start_time=time(16, 0),
            end_time=time(17, 0),
            effective_from=appointment_date,
        )
        slot_start = timezone.make_aware(datetime.combine(appointment_date, time(16, 0)))
        self.client.login(username='highstudent', password='StrongPass123!')

        response = self.client.post(reverse('counselor:book_appointment'), {
            'availability_id': rule.id,
            'starts_at': slot_start.isoformat(),
        })

        self.assertEqual(response.status_code, 302)
        self.assertFalse(AppointmentBooking.objects.filter(student=self.high_student).exists())

    def test_calendar_month_navigation_and_validation(self):
        for user, route in (
            (self.counselor, 'counselor:availability'),
            (self.high_student, 'counselor:appointment_calendar'),
        ):
            self.client.force_login(user)
            response = self.client.get(reverse(route), {'month': '2028-02', 'date': '2028-02-29'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.context['calendar_days']), 29)
            self.assertEqual(response.context['previous_month'], '2028-01')
            self.assertEqual(response.context['next_month'], '2028-03')
            self.assertEqual(response.context['selected_date'].isoformat(), '2028-02-29')
            response = self.client.get(reverse(route), {'month': '2027-12'})
            self.assertEqual(response.context['next_month'], '2028-01')
            for params in ({'month': '2028-13'}, {'month': '2028-02', 'date': '2028-02-30'},
                           {'month': '2028-02', 'date': '2028-03-01'}, {'month': 'abc'}):
                self.assertEqual(self.client.get(reverse(route), params).status_code, 400)

    def test_future_month_slots_and_availability_errors(self):
        future = timezone.localdate().replace(day=1) + timedelta(days=65)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=future.weekday(), start_time=time(13),
            end_time=time(14), effective_from=future, effective_until=future,
        )
        query = {'month': future.strftime('%Y-%m'), 'date': future.isoformat()}
        self.client.force_login(self.high_student)
        response = self.client.get(reverse('counselor:appointment_calendar'), {**query, 'counselor_id': self.counselor.id})
        self.assertContains(response, '1:00 PM to 2:00 PM')
        self.assertContains(response, 'Book slot')
        self.client.force_login(self.counselor)
        response = self.client.get(reverse('counselor:availability'), query)
        self.assertContains(response, '1:00 PM to 2:00 PM')
        response = self.client.post(reverse('counselor:availability') + f'?month={query["month"]}&date={query["date"]}', {
            'save_availability': '1', 'availability-weekday': future.weekday(),
            'availability-effective_from': future.isoformat(),
            'availability-effective_until': future.isoformat(),
            'availability-start_time': '13:00', 'availability-end_time': '14:00',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['availability_errors'])
        self.assertContains(response, 'overlaps another availability slot')
        self.assertEqual(CounselorAvailability.objects.filter(pk=rule.pk).count(), 1)

    def test_calendar_preserves_counselor_and_reports_unavailable_time(self):
        future = timezone.localdate().replace(day=1) + timedelta(days=65)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=future.weekday(), start_time=time(13),
            end_time=time(14), effective_from=future, effective_until=future,
        )
        starts_at = timezone.make_aware(datetime.combine(future, time(13)))
        CounselorUnavailableTime.objects.create(
            counselor=self.counselor, starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=1), reason='Unavailable',
        )
        self.client.force_login(self.high_student)
        response = self.client.get(reverse('counselor:appointment_calendar'), {
            'month': future.strftime('%Y-%m'), 'date': future.isoformat(), 'counselor_id': self.counselor.id,
        })
        self.assertContains(response, 'Unavailable')
        self.assertNotContains(response, 'Book slot')
        self.assertContains(response, f'counselor_id={self.counselor.id}')
        self.assertTrue(response.context['selected_day']['has_unavailable'])
        self.assertEqual(response.context['selected_day']['slots'][0]['availability'], rule)

    def test_counselor_can_mark_entire_future_day_unavailable(self):
        day = timezone.localdate() + timedelta(days=7)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor,
            weekday=day.weekday(),
            start_time=time(13),
            end_time=time(14),
            effective_from=day,
            effective_until=day,
        )
        self.client.force_login(self.counselor)
        calendar_url = (
            f'{reverse("counselor:availability")}?month={day:%Y-%m}&date={day:%Y-%m-%d}'
        )
        calendar_response = self.client.get(calendar_url)
        self.assertContains(calendar_response, 'Mark entire day unavailable')
        self.assertContains(calendar_response, 'id="unavailable-day-modal"')

        response = self.client.post(calendar_url, {
            'save_unavailable_day': '1',
            'unavailable_day': day.isoformat(),
        })

        self.assertRedirects(response, calendar_url)
        period = CounselorUnavailableTime.objects.get(counselor=self.counselor)
        expected_start = timezone.make_aware(datetime.combine(day, time.min))
        expected_end = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))
        self.assertEqual(period.starts_at, expected_start)
        self.assertEqual(period.ends_at, expected_end)
        self.assertEqual(period.reason, 'Unavailable all day')

        response = self.client.get(calendar_url)
        selected_day = response.context['selected_day']
        self.assertTrue(selected_day['has_unavailable'])
        self.assertFalse(selected_day['has_available'])
        self.assertTrue(selected_day['has_all_day_unavailable'])
        self.assertEqual(selected_day['events'][0]['label'], 'All day')
        self.assertContains(response, 'This entire day is marked unavailable.')
        self.assertContains(response, 'month-calendar__day--all-day-unavailable')
        self.assertContains(response, 'schedule-event--all-day-unavailable')
        self.assertNotContains(
            response,
            '<button class="btn btn-secondary" type="button" data-open-unavailable-day>Mark entire day unavailable</button>',
        )
        self.assertNotContains(response, 'class="btn btn-primary schedule-day__add-slot"')
        self.assertContains(response, 'Remove unavailable time')

        self.client.force_login(self.high_student)
        student_calendar = self.client.get(reverse('counselor:appointment_calendar'), {
            'counselor_id': self.counselor.pk,
            'month': day.strftime('%Y-%m'),
            'date': day.isoformat(),
        })
        self.assertFalse(student_calendar.context['selected_day']['has_available'])
        self.assertTrue(student_calendar.context['selected_day']['has_unavailable'])
        self.assertTrue(student_calendar.context['selected_day']['has_all_day_unavailable'])
        self.assertContains(student_calendar, 'month-calendar__day--all-day-unavailable')
        self.assertEqual(
            student_calendar.context['selected_day']['slots'][0]['status'],
            'unavailable',
        )

        stale_booking = self.client.post(reverse('counselor:book_appointment'), {
            'availability_id': rule.pk,
            'starts_at': expected_start.replace(hour=13).isoformat(),
        })
        self.assertEqual(stale_booking.status_code, 302)
        self.assertFalse(AppointmentBooking.objects.filter(
            student=self.high_student,
            status=AppointmentBooking.Status.BOOKED,
        ).exists())

        self.client.force_login(self.counselor)
        remove_response = self.client.post(
            f'{reverse("counselor:delete_unavailable_time", args=[period.pk])}'
            f'?month={day:%Y-%m}&date={day:%Y-%m-%d}',
        )
        self.assertRedirects(remove_response, calendar_url)
        self.assertFalse(CounselorUnavailableTime.objects.filter(pk=period.pk).exists())

    def test_counselor_cannot_mark_booked_appointment_day_unavailable(self):
        day = timezone.localdate() + timedelta(days=7)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor,
            weekday=day.weekday(),
            start_time=time(13),
            end_time=time(14),
            effective_from=day,
            effective_until=day,
        )
        starts_at = timezone.make_aware(datetime.combine(day, time(13)))
        booking = AppointmentBooking.objects.create(
            student=self.high_student,
            counselor=self.counselor,
            availability=rule,
            starts_at=starts_at,
            ends_at=starts_at + timedelta(hours=1),
        )
        self.client.force_login(self.counselor)

        calendar_url = (
            f'{reverse("counselor:availability")}?month={day:%Y-%m}&date={day:%Y-%m-%d}'
        )
        invalid_date_response = self.client.post(calendar_url, {
            'save_unavailable_day': '1',
            'unavailable_day': f'{day.year}-02-31',
        })
        self.assertEqual(invalid_date_response.status_code, 200)
        self.assertContains(invalid_date_response, 'Choose a valid future date to mark unavailable.')
        self.assertFalse(CounselorUnavailableTime.objects.filter(counselor=self.counselor).exists())

        response = self.client.post(calendar_url, {
            'save_unavailable_day': '1',
            'unavailable_day': day.isoformat(),
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Manage the appointment before marking the whole day unavailable.')
        self.assertEqual(response.context['unavailable_day_error'], (
            'This day has a booked student appointment. Manage the appointment before marking the whole day unavailable.'
        ))
        self.assertFalse(CounselorUnavailableTime.objects.filter(counselor=self.counselor).exists())
        booking.refresh_from_db()
        self.assertEqual(booking.status, AppointmentBooking.Status.BOOKED)

    def test_calendar_shows_past_bookings_but_not_same_day_as_available(self):
        today = timezone.localdate()
        yesterday = today - timedelta(days=1)
        rule = CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=yesterday.weekday(), start_time=time(13),
            end_time=time(14), effective_from=yesterday, effective_until=yesterday,
        )
        starts_at = timezone.make_aware(datetime.combine(yesterday, time(13)))
        AppointmentBooking.objects.create(
            student=self.high_student, counselor=self.counselor, availability=rule,
            starts_at=starts_at, ends_at=starts_at + timedelta(hours=1),
        )
        CounselorAvailability.objects.create(
            counselor=self.counselor, weekday=today.weekday(), start_time=time(23),
            end_time=time(23, 59), effective_from=today, effective_until=today,
        )
        self.client.force_login(self.counselor)
        response = self.client.get(reverse('counselor:availability'), {
            'month': yesterday.strftime('%Y-%m'), 'date': yesterday.isoformat(),
        })
        self.assertContains(response, self.high_student.username)
        response = self.client.get(reverse('counselor:availability'), {
            'month': today.strftime('%Y-%m'), 'date': today.isoformat(),
        })
        self.assertFalse(response.context['selected_day']['has_available'])

    def test_weekly_elevated_digest_sends_once_per_counselor_and_week(self):
        output = StringIO()
        call_command('send_weekly_elevated_digest', stdout=output)
        call_command('send_weekly_elevated_digest', stdout=output)

        self.assertEqual(CounselorDigestDelivery.objects.filter(counselor=self.counselor).count(), 1)
        digest = UserNotification.objects.filter(
            recipient=self.counselor,
            kind=UserNotification.Kind.WEEKLY_DIGEST,
        )
        self.assertEqual(digest.count(), 1)
        self.assertIn('elevated Wellbeing Check result last week', digest.first().body)
