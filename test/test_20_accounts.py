import re
import base64
from urllib.parse import urlparse
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.mail import EmailMessage
from django.test import override_settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.apps import apps
from django.db import connection
from importlib import import_module
from types import SimpleNamespace

from accounts.models import PushSubscription, UserNotification
from accounts.email_backend import GmailApiEmailBackend, GmailEmailBackendError, GMAIL_SEND_URL

from .helpers import create_counselor, create_student, create_support_admin


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class AccountFlowTests(TestCase):
    def verify_latest_email(self):
        match = re.search(r'https?://\S+', mail.outbox[-1].body)
        self.assertIsNotNone(match, mail.outbox[-1].body)
        return self.client.get(urlparse(match.group()).path)

    def test_user_can_register_log_in_and_log_out(self):
        register_response = self.client.post(
            reverse('register'),
            {
                'username': 'accountstudent',
                'email': 'accountstudent@example.com',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
                'program': 'STEM',
                'year_level': '11',
            },
        )

        self.assertRedirects(register_response, reverse('verification_sent'))
        user = get_user_model().objects.get(username='accountstudent')
        self.assertFalse(user.is_active)
        self.assertNotIn('_auth_user_id', self.client.session)

        unverified_login = self.client.post(
            reverse('login'),
            {'username': 'accountstudent', 'password': 'StrongPass123!'},
        )
        self.assertContains(unverified_login, 'Verify your email address before signing in')

        verification_response = self.verify_latest_email()
        self.assertContains(verification_response, 'Your email is verified. You can now sign in.')
        user.refresh_from_db()
        self.assertTrue(user.is_active)

        login_response = self.client.post(
            reverse('login'),
            {'username': 'accountstudent', 'password': 'StrongPass123!'},
        )

        self.assertEqual(login_response.status_code, 302)
        self.assertEqual(login_response.url, reverse('home'))

    def test_gmail_backend_sends_email_message_through_requests(self):
        backend = GmailApiEmailBackend()
        session = Mock()
        credentials = Mock(token='access-token')
        email = EmailMessage(
            subject='Verify account',
            body='Click the verification link.',
            from_email='StudentSense <studentsense953@gmail.com>',
            to=['student@example.com'],
        )

        with patch('accounts.email_backend.AuthorizedSession', return_value=session) as authorized_session:
            with patch.object(backend, '_credentials', return_value=credentials):
                self.assertEqual(backend.send_messages([email]), 1)

        authorized_session.assert_called_once_with(credentials)
        session.post.assert_called_once()
        send_call = session.post.call_args
        self.assertEqual(send_call.args[0], GMAIL_SEND_URL)
        self.assertEqual(send_call.kwargs['timeout'], 30)
        raw_message = send_call.kwargs['json']['raw']
        decoded_message = base64.urlsafe_b64decode(raw_message.encode('ascii')).decode('utf-8')
        self.assertIn('Subject: Verify account', decoded_message)
        self.assertIn('Click the verification link.', decoded_message)
        session.close.assert_called_once()

    def test_gmail_backend_surfaces_network_errors(self):
        backend = GmailApiEmailBackend()
        session = Mock()
        session.post.side_effect = OSError('Network is unreachable')
        email = EmailMessage(
            subject='Verify account',
            body='Click the verification link.',
            from_email='StudentSense <studentsense953@gmail.com>',
            to=['student@example.com'],
        )

        with patch('accounts.email_backend.AuthorizedSession', return_value=session):
            with patch.object(backend, '_credentials', return_value=Mock(token='access-token')):
                with self.assertRaises(GmailEmailBackendError) as error:
                    backend.send_messages([email])

        self.assertIsInstance(error.exception.__cause__, OSError)
        session.close.assert_called_once()

    def test_invalid_verification_token_does_not_activate_account(self):
        self.client.post(reverse('register'), {
            'username': 'badverification',
            'email': 'badverification@example.com',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
            'year_level': '10',
        })
        user = get_user_model().objects.get(username='badverification')

        response = self.client.get(reverse('verify_email', kwargs={'token': 'invalid-token'}))

        self.assertContains(response, 'Verification link is invalid')
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertIsNone(user.studentprofile.email_verified_at)

    @override_settings(EMAIL_VERIFICATION_RESEND_COOLDOWN=0)
    def test_resend_sends_new_link_without_exposing_account_existence(self):
        self.client.post(reverse('register'), {
            'username': 'resendstudent',
            'email': 'resendstudent@example.com',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
            'year_level': '10',
        })
        initial_email_count = len(mail.outbox)

        response = self.client.post(reverse('resend_verification'), {
            'email': 'resendstudent@example.com',
        }, follow=True)

        self.assertRedirects(response, reverse('resend_verification'))
        self.assertEqual(len(mail.outbox), initial_email_count + 1)
        self.assertContains(response, 'If an unverified account exists for that address')
        missing_account_response = self.client.post(reverse('resend_verification'), {
            'email': 'missing@example.com',
        }, follow=True)
        self.assertContains(missing_account_response, 'If an unverified account exists for that address')
        self.assertEqual(len(mail.outbox), initial_email_count + 1)

    def test_logout_redirects_to_home_and_blocks_protected_pages(self):
        create_student('logoutguard')
        self.client.login(username='logoutguard', password='StrongPass123!')

        response = self.client.post(reverse('logout'))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('home'))
        self.assertNotIn('_auth_user_id', self.client.session)

        protected_response = self.client.get(reverse('intake:create'))
        self.assertEqual(protected_response.status_code, 302)
        self.assertIn('/accounts/login/', protected_response.url)

    def test_logout_accepts_direct_get_requests(self):
        create_student('getlogout')
        self.client.login(username='getlogout', password='StrongPass123!')

        response = self.client.get(reverse('logout'))

        self.assertRedirects(response, reverse('home'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_registration_creates_user_profile_record(self):
        self.client.post(
            reverse('register'),
            {
                'username': 'profilestudent',
                'email': 'profilestudent@example.com',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
                'program': 'ABM',
                'year_level': '12',
            },
        )

        user = get_user_model().objects.get(username='profilestudent')
        self.assertEqual(user.studentprofile.program, 'ABM')
        self.assertEqual(user.studentprofile.year_level, '12')

    def test_junior_student_registers_without_strand(self):
        response = self.client.post(reverse('register'), {
            'username': 'juniorstudent',
            'email': 'juniorstudent@example.com',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
            'year_level': '7',
        })
        self.assertEqual(response.status_code, 302)
        profile = get_user_model().objects.get(username='juniorstudent').studentprofile
        self.assertEqual((profile.year_level, profile.program), ('7', ''))

    def test_teacher_signup_requires_admin_approval_before_teacher_tools(self):
        response = self.client.post(reverse('register_teacher'), {
            'username': 'newteacher',
            'first_name': 'Taylor',
            'last_name': 'Teacher',
            'email': 'newteacher@example.com',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
            'program': 'Guidance Office',
            'phone_number': '+639171234567',
        })

        self.assertEqual(response.status_code, 302)
        teacher = get_user_model().objects.get(username='newteacher')
        self.assertTrue(teacher.studentprofile.is_teacher)
        self.assertFalse(teacher.studentprofile.is_teacher_approved)
        self.assertEqual(teacher.studentprofile.phone_number, '+639171234567')

        self.assertFalse(teacher.is_active)
        self.assertFalse(self.client.login(username='newteacher', password='StrongPass123!'))
        referral_response = self.client.get(reverse('counselor:teacher_referral'))
        self.assertEqual(referral_response.status_code, 302)

    def test_inactive_staff_login_explains_status_only_with_correct_password(self):
        for role in ('teacher', 'counselor'):
            with self.subTest(role=role):
                response = self.client.post(reverse('register'), {
                    'role': role, 'username': f'pending {role}', 'first_name': 'Pending',
                    'last_name': 'Staff', 'email': f'{role}@example.com',
                    'password1': 'StrongPass123!', 'password2': 'StrongPass123!',
                    'program': 'Guidance', 'phone_number': '123456',
                })
                self.assertEqual(response.status_code, 302)
                self.assertRedirects(response, reverse('verification_sent'))
                self.client.get(reverse('login'))
                response = self.client.post(reverse('login'), {
                    'username': f'pending {role}', 'password': 'StrongPass123!',
                })
                self.assertContains(response, 'Verify your email address before signing in')
                self.assertNotIn('_auth_user_id', self.client.session)
                response = self.client.post(reverse('login'), {
                    'username': f'pending {role}', 'password': 'WrongPass123!',
                })
                self.assertContains(response, 'Please enter a correct')
                self.assertNotContains(response, 'awaiting administrator approval')
                self.verify_latest_email()
                response = self.client.post(reverse('login'), {
                    'username': f'pending {role}', 'password': 'StrongPass123!',
                })
                self.assertContains(response, 'awaiting administrator approval')

        student = create_student('inactive_student')
        student.is_active = False
        student.save(update_fields=['is_active'])
        response = self.client.post(reverse('login'), {
            'username': student.username, 'password': 'StrongPass123!',
        })
        self.assertContains(response, 'Please enter a correct')
        self.assertNotContains(response, 'awaiting approval')

    def test_registration_accepts_spaces_and_rejects_duplicate_or_invalid_usernames(self):
        data = {
            'username': 'Maria Clara',
            'email': 'maria@example.com',
            'password1': 'StrongPass123!',
            'password2': 'StrongPass123!',
            'year_level': '7',
        }
        response = self.client.post(reverse('register'), data)
        self.assertRedirects(response, reverse('verification_sent'))
        self.verify_latest_email()
        self.assertTrue(self.client.login(username='Maria Clara', password='StrongPass123!'))
        self.client.post(reverse('logout'))
        response = self.client.post(reverse('register'), {**data, 'username': 'maria clara'})
        self.assertContains(response, 'A user with that username already exists.')
        response = self.client.post(reverse('register'), {**data, 'username': 'Invalid/name'})
        self.assertContains(response, 'Use letters, numbers, spaces')

    def test_staff_registration_approval_and_access(self):
        admin = create_support_admin()
        self.assertTrue(admin.studentprofile.is_support_admin)
        other_counselor = create_counselor('regular_counselor')
        for role in ('teacher', 'counselor'):
            data = {
                'role': role,
                'username': f'New {role}',
                'first_name': 'New',
                'last_name': 'Staff',
                'email': f'{role}@example.com',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
                'program': 'School',
                'phone_number': '123456',
            }
            response = self.client.post(reverse('register'), data)
            self.assertRedirects(response, reverse('verification_sent'))
            staff = get_user_model().objects.get(username=data['username'])
            self.assertFalse(staff.is_active)
            self.assertFalse(self.client.login(username=staff.username, password=data['password1']))
            self.client.force_login(other_counselor)
            self.assertEqual(self.client.get(reverse('counselor:teacher_approvals')).status_code, 403)
            self.assertEqual(self.client.post(reverse('counselor:teacher_approvals'), {
                'staff_id': staff.pk, 'status': 'active',
            }).status_code, 403)
            self.client.force_login(admin)
            early_approval = self.client.post(reverse('counselor:teacher_approvals'), {
                'staff_id': staff.pk, 'status': 'active',
            })
            self.assertRedirects(early_approval, reverse('counselor:teacher_approvals'))
            staff.refresh_from_db()
            self.assertFalse(staff.is_active)
            self.assertEqual(staff.studentprofile.staff_access_status, 'pending')
            self.verify_latest_email()
            staff.refresh_from_db()
            self.assertFalse(staff.is_active)
            self.assertIsNotNone(staff.studentprofile.email_verified_at)
            self.assertRedirects(self.client.post(reverse('counselor:teacher_approvals'), {
                'staff_id': staff.pk, 'status': 'active',
            }), reverse('counselor:teacher_approvals'))
            staff.refresh_from_db()
            self.assertTrue(staff.is_active)
            if role == 'teacher':
                self.assertTrue(staff.studentprofile.is_teacher_approved)
            self.client.logout()
            self.assertTrue(self.client.login(username=staff.username, password=data['password1']))
            protected = 'counselor:teacher_referral' if role == 'teacher' else 'counselor:dashboard'
            self.assertEqual(self.client.get(reverse(protected)).status_code, 200)
            self.client.force_login(admin)
            approval_page = self.client.get(reverse('counselor:teacher_approvals'))
            self.assertContains(
                approval_page,
                f'Disable access for {staff.username}? They will lose access to staff tools.',
            )
            disable = self.client.post(reverse('counselor:teacher_approvals'), {'staff_id': staff.pk, 'status': 'disabled'})
            staff.refresh_from_db()
            if role == 'teacher':
                self.assertEqual(disable.status_code, 302)
                self.assertFalse(staff.is_active)
                self.client.logout()
                self.assertFalse(self.client.login(username=staff.username, password=data['password1']))
            else:
                self.assertRedirects(disable, reverse('counselor:teacher_approvals'))
                self.assertFalse(staff.is_active)
                self.client.logout()
                self.assertFalse(self.client.login(username=staff.username, password=data['password1']))
                self.client.force_login(admin)
                enable = self.client.post(reverse('counselor:teacher_approvals'), {
                    'staff_id': staff.pk, 'status': 'active',
                })
                self.assertRedirects(enable, reverse('counselor:teacher_approvals'))
                staff.refresh_from_db()
                self.assertTrue(staff.is_active)
        self.client.force_login(admin)
        self.assertEqual(self.client.post(reverse('counselor:teacher_approvals'), {
            'staff_id': admin.pk, 'status': 'disabled',
        }).status_code, 404)

    def test_staff_approval_page_counts_and_prioritizes_pending_accounts(self):
        admin = create_support_admin()
        pending = create_counselor('pending_staff')
        pending.is_active = False
        pending.save(update_fields=['is_active'])
        active = create_counselor('active_staff')
        disabled = create_counselor('disabled_staff')
        disabled.is_active = False
        disabled.save(update_fields=['is_active'])
        disabled.studentprofile.staff_access_status = 'disabled'
        disabled.studentprofile.save(update_fields=['staff_access_status'])
        self.client.force_login(admin)

        response = self.client.get(reverse('counselor:teacher_approvals'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['pending_count'], 1)
        self.assertEqual(response.context['active_count'], 1)
        self.assertEqual(response.context['disabled_count'], 1)
        self.assertEqual(
            [member.username for member in response.context['staff']],
            [pending.username, active.username, disabled.username],
        )

    def test_registration_role_select_and_invalid_role(self):
        for role in ('student', 'teacher', 'counselor'):
            response = self.client.get(reverse('register'), {'role': role})
            self.assertContains(response, 'Account type')
            self.assertContains(response, f'value="{role}" selected')
        self.assertEqual(self.client.get(reverse('register'), {'role': 'other'}).status_code, 400)
        self.assertEqual(self.client.post(reverse('register'), {'role': 'other'}).status_code, 400)

    def test_inactive_counselor_is_not_discoverable_or_available_to_message(self):
        counselor = create_counselor('pending_counselor')
        counselor.is_active = False
        counselor.save(update_fields=['is_active'])
        student = create_student('approval_student')
        self.client.force_login(student)
        self.assertNotContains(self.client.get(reverse('counselor:messages_home')), counselor.username)
        self.assertNotContains(self.client.get(reverse('counselor:appointment_calendar')), counselor.username)
        self.assertEqual(self.client.get(reverse('counselor:student_conversation', args=[counselor.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('counselor:start_student_conversation', args=[counselor.pk])).status_code, 404)

    def test_admin_migration_preserves_account_and_rejects_conflicts(self):
        migrate = import_module('accounts.migrations.0006_support_admin').rename_and_assign_admin
        admin = create_support_admin()
        password = admin.password
        admin.username = 'counselor_demo'
        admin.save(update_fields=['username'])
        admin.studentprofile.is_support_admin = False
        admin.studentprofile.save(update_fields=['is_support_admin'])
        conflict = create_student('Counselor_Admin')
        with self.assertRaisesRegex(RuntimeError, 'already exists'):
            migrate(apps, SimpleNamespace(connection=connection))
        conflict.delete()
        migrate(apps, SimpleNamespace(connection=connection))
        admin.refresh_from_db()
        self.assertEqual(admin.username, 'counselor_admin')
        self.assertEqual(admin.password, password)
        self.assertTrue(admin.studentprofile.is_support_admin)

    def test_notification_inbox_is_private_and_can_mark_notifications_read(self):
        student = create_student('notifyowner')
        other_student = create_student('notifyother')
        own_notice = UserNotification.objects.create(
            recipient=student,
            kind=UserNotification.Kind.REFERRAL,
            title='Teacher referral',
            body='A teacher referred you.',
        )
        other_notice = UserNotification.objects.create(
            recipient=other_student,
            kind=UserNotification.Kind.REFERRAL,
            title='Private other notice',
            body='Not for this account.',
        )
        self.client.login(username=student.username, password='StrongPass123!')

        inbox = self.client.get(reverse('notifications'))
        forbidden_mark = self.client.post(reverse('mark_notification_read', args=[other_notice.id]))
        read_response = self.client.post(reverse('mark_notification_read', args=[own_notice.id]))

        self.assertContains(inbox, 'A teacher referred you.')
        self.assertNotContains(inbox, 'Not for this account.')
        self.assertRedirects(forbidden_mark, reverse('notifications'))
        self.assertRedirects(read_response, reverse('notifications'))
        own_notice.refresh_from_db()
        self.assertIsNotNone(own_notice.read_at)

    def test_push_subscription_is_stored_for_signed_in_user(self):
        student = create_student('pushsubscriber')
        self.client.login(username=student.username, password='StrongPass123!')

        response = self.client.post(
            reverse('push_subscription'),
            data='{"endpoint":"https://push.example/sub/1","keys":{"p256dh":"public-key","auth":"auth-key"}}',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(PushSubscription.objects.filter(user=student, endpoint='https://push.example/sub/1').exists())
