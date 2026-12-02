import os
import re
from datetime import timedelta

os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

from django.core import mail
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.utils import timezone

from playwright.sync_api import sync_playwright
from unittest.mock import patch

from .helpers import create_counselor, create_result_for_student, create_student, create_support_admin


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class BrowserFlowTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        launch_options = {'headless': True}
        if os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH'):
            launch_options['executable_path'] = os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH']
        cls.browser = cls.playwright.chromium.launch(**launch_options)
        cls.video_dir = os.path.join(os.getcwd(), 'test', 'videos')
        os.makedirs(cls.video_dir, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def setUp(self):
        self.context = self.browser.new_context(
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
            record_video_dir=self.__class__.video_dir,
            record_video_size={"width": 390, "height": 844},
        )
        self.page = self.context.new_page()
        self.page.set_default_timeout(8000)

    def tearDown(self):
        self.page.close()
        # close context to flush and save the recorded video
        try:
            self.context.close()
        except Exception:
            pass

    def open_mobile_menu(self):
        self.page.get_by_role('link', name='More').first.click()
        self.page.wait_for_url(f'{self.live_server_url}/more/')

    def login_as(self, username):
        self.context.clear_cookies()
        self.page.goto(f'{self.live_server_url}/accounts/login/')
        self.page.locator('input[name="username"]').fill(username)
        self.page.locator('input[name="password"]').fill('StrongPass123!')
        self.page.get_by_role('button', name='Log in').click()
        self.page.wait_for_url(f'{self.live_server_url}/')

    def test_student_bottom_navigation_stays_on_one_row(self):
        student = create_student('bottomnavstudent')
        self.login_as(student.username)

        item_positions = self.page.locator('.bottom-nav a').evaluate_all(
            'items => items.map(item => item.getBoundingClientRect().top)'
        )

        self.assertEqual(len(item_positions), 5)
        self.assertEqual(len({round(position) for position in item_positions}), 1)

    def test_wellbeing_transition_preserves_scroll_and_animates(self):
        student = create_student('checkinmotionstudent')
        self.login_as(student.username)
        self.page.set_viewport_size({"width": 390, "height": 600})
        self.page.emulate_media(reduced_motion='no-preference')
        self.page.goto(f'{self.live_server_url}/intake/new/')

        self.assertIn('Question 1 of 22', self.page.locator('#intake-step-label').inner_text())
        self.assertEqual(
            self.page.locator('.intake-progress__track').get_attribute('aria-valuemax'),
            '22',
        )
        self.assertEqual(
            self.page.locator('.intake-question:visible h3').inner_text(),
            'Q1. Do you feel worn out at the end of the school day?',
        )
        question_styles = self.page.locator('.intake-question:visible h3').evaluate(
            'element => ({'
            'color: getComputedStyle(element).color,'
            'background: getComputedStyle(element).backgroundColor,'
            'weight: getComputedStyle(element).fontWeight,'
            'borderLeftWidth: getComputedStyle(element).borderLeftWidth'
            '})'
        )
        choice_styles = self.page.locator('.intake-question:visible label').first.evaluate(
            'element => ({'
            'background: getComputedStyle(element).backgroundColor,'
            'weight: getComputedStyle(element).fontWeight'
            '})'
        )
        self.assertEqual(question_styles['color'], 'rgb(20, 33, 61)')
        self.assertEqual(question_styles['background'], 'rgba(0, 0, 0, 0)')
        self.assertEqual(question_styles['weight'], '800')
        self.assertEqual(question_styles['borderLeftWidth'], '0px')
        self.assertEqual(choice_styles['background'], 'rgb(255, 255, 255)')
        self.assertLess(int(choice_styles['weight']), int(question_styles['weight']))
        question_width = self.page.locator(
            '.intake-question:visible .likert-field > div[id^="id_q"]'
        ).evaluate('element => element.getBoundingClientRect().width')
        choice_widths = self.page.locator('.intake-question:visible label').evaluate_all(
            'elements => elements.map(element => element.getBoundingClientRect().width)'
        )
        self.assertEqual(len(choice_widths), 5)
        self.assertTrue(all(abs(width - question_width) < 1 for width in choice_widths))

        last_choice = self.page.locator('input[name="q1"]').nth(4)
        last_choice.scroll_into_view_if_needed()
        scroll_before = self.page.evaluate('window.scrollY')
        self.assertGreater(scroll_before, 0)

        last_choice.check()
        self.page.wait_for_function(
            "document.querySelector('#intake-step-label').textContent === 'Question 2 of 22'"
        )

        self.assertEqual(self.page.evaluate('window.scrollY'), scroll_before)
        self.assertEqual(
            self.page.locator('.intake-question:visible').evaluate(
                'element => getComputedStyle(element).animationName'
            ),
            'intake-step-enter',
        )

    def verification_url_for(self, username):
        email_message = next(message for message in reversed(mail.outbox) if username in message.body)
        match = re.search(r'https?://\S+', email_message.body)
        self.assertIsNotNone(match, email_message.body)
        return match.group()

    def assert_clear_of_bottom_nav(self, selector):
        target = self.page.locator(selector).last
        target.evaluate("element => element.scrollIntoView({block: 'center', behavior: 'instant'})")
        target.evaluate('''element => {
            const target = element.getBoundingClientRect();
            const nav = document.querySelector('.bottom-nav').getBoundingClientRect();
            if (target.left < nav.right && target.right > nav.left && target.bottom > nav.top) {
                window.scrollBy({top: target.bottom - nav.top + 16, behavior: 'instant'});
            }
        }''')
        geometry = target.evaluate('''element => {
            const target = element.getBoundingClientRect();
            const nav = document.querySelector('.bottom-nav').getBoundingClientRect();
            const hit = document.elementFromPoint(
                (target.left + target.right) / 2, (target.top + target.bottom) / 2
            );
            const clipped = [];
            for (let ancestor = element.parentElement; ancestor; ancestor = ancestor.parentElement) {
                const style = getComputedStyle(ancestor);
                const bounds = ancestor.getBoundingClientRect();
                if (['hidden', 'clip', 'auto', 'scroll'].includes(style.overflowY)
                    && (target.top < bounds.top - 1 || target.bottom > bounds.bottom + 1)) {
                    clipped.push(ancestor.className || ancestor.tagName);
                }
            }
            return {
                target: {left: target.left, right: target.right, top: target.top, bottom: target.bottom},
                nav: {left: nav.left, right: nav.right, top: nav.top, bottom: nav.bottom},
                clipped,
                reachable: element.contains(hit),
                width: window.innerWidth,
                height: window.innerHeight,
                documentWidth: document.documentElement.scrollWidth,
            };
        }''')
        target_rect, nav = geometry['target'], geometry['nav']
        overlap = (
            target_rect['left'] < nav['right'] and target_rect['right'] > nav['left']
            and target_rect['top'] < nav['bottom'] and target_rect['bottom'] > nav['top']
        )
        self.assertFalse(overlap, geometry)
        self.assertFalse(geometry['clipped'], geometry)
        self.assertTrue(geometry['reachable'], geometry)
        self.assertGreaterEqual(target_rect['top'], 0, geometry)
        self.assertLessEqual(target_rect['bottom'], geometry['height'] + 1, geometry)
        self.assertLessEqual(geometry['documentWidth'], geometry['width'] + 1, geometry)

    def test_bottom_navigation_keeps_content_accessible_across_roles_and_sizes(self):
        student = create_student('layoutbrowserstudent')
        counselor = create_counselor('layoutbrowsercounselor')
        teacher = create_student('layoutbrowserteacher')
        teacher.studentprofile.is_teacher = True
        teacher.studentprofile.is_teacher_approved = True
        teacher.studentprofile.save(update_fields=['is_teacher', 'is_teacher_approved'])
        sizes = [(320, 568), (390, 844), (768, 1024), (1024, 768), (1440, 900), (568, 320)]
        for user, pages in (
            (student, [('/more/', '.more-card--logout'), (f'/counselor/messages/counselor/{counselor.id}/', '.chat-room__composer')]),
            (teacher, [('/more/', '.more-card--logout'), ('/counselor/teacher/referral/', '.form-card button[type="submit"]')]),
            (counselor, [('/more/', '.more-card--logout'), (f'/counselor/messages/student/{student.id}/', '.chat-room__composer')]),
        ):
            self.login_as(user.username)
            for path, target in pages:
                for width, height in sizes:
                    with self.subTest(role=user.username, path=path, width=width, height=height):
                        self.page.set_viewport_size({'width': width, 'height': height})
                        self.page.goto(f'{self.live_server_url}{path}')
                        if height <= 320 and target == '.chat-room__composer':
                            self.assert_clear_of_bottom_nav('.chat-room__composer textarea')
                            self.assert_clear_of_bottom_nav('.chat-room__composer a')
                        else:
                            self.assert_clear_of_bottom_nav(target)
                        expected_nav_count = 4 if user.studentprofile.is_teacher else 5
                        self.assertEqual(self.page.locator('.bottom-nav a').count(), expected_nav_count)
                        self.assertTrue(self.page.locator('.bottom-nav a').first.is_visible())

    def test_bottom_navigation_has_role_home_links_for_students_and_counselors(self):
        student = create_student('homebuttonstudent')
        counselor = create_counselor('homebuttoncounselor')

        for user in (student, counselor):
            with self.subTest(role=user.username):
                self.login_as(user.username)
                self.page.goto(f'{self.live_server_url}/more/')
                home_link = self.page.locator('.bottom-nav a[href="/"]')
                self.assertEqual(home_link.count(), 1)
                self.assertEqual(home_link.inner_text(), 'Home')
                self.assertEqual(self.page.locator('.bottom-nav a').count(), 5)
                home_link.click()
                self.page.wait_for_url(self.live_server_url + '/')

    def test_bottom_navigation_reserves_space_after_height_change(self):
        student = create_student('layoutresizestudent')
        self.login_as(student.username)
        self.page.goto(f'{self.live_server_url}/more/')
        self.page.locator('.bottom-nav').evaluate("nav => { nav.style.minHeight = '130px'; }")
        self.page.wait_for_function(
            "() => parseFloat(getComputedStyle(document.body).getPropertyValue('--bottom-nav-clearance')) >= 146"
        )
        self.assert_clear_of_bottom_nav('.more-card--logout')

    def test_staff_approval_cards_support_search_status_and_actions(self):
        admin = create_support_admin()
        pending = create_counselor('pendingcard')
        pending.is_active = False
        pending.save(update_fields=['is_active'])
        active = create_counselor('activecard')
        disabled = create_counselor('disabledcard')
        disabled.is_active = False
        disabled.save(update_fields=['is_active'])
        disabled.studentprofile.staff_access_status = 'disabled'
        disabled.studentprofile.save(update_fields=['staff_access_status'])
        self.login_as(admin.username)
        self.page.goto(f'{self.live_server_url}/counselor/teacher-approvals/')

        cards = self.page.locator('[data-staff-card]')
        self.assertEqual(cards.count(), 3)
        self.assertEqual(cards.nth(0).get_attribute('data-status'), 'pending')
        self.assertEqual(self.page.locator('.staff-approval-summary__item strong').all_inner_texts(), ['1', '1', '1'])

        self.page.locator('#staff-status-filter').select_option('disabled')
        self.assertTrue(self.page.locator('[data-staff-card][data-status="disabled"]').is_visible())
        self.assertFalse(self.page.locator('[data-staff-card][data-status="pending"]').is_visible())
        self.page.locator('#staff-search').fill('pendingcard')
        self.assertTrue(self.page.locator('[data-staff-filter-empty]').is_visible())

        self.page.locator('#staff-search').fill('')
        self.page.locator('#staff-status-filter').select_option('all')
        active_card = self.page.locator('[data-staff-card][data-search*="activecard"]')
        self.page.once('dialog', lambda dialog: dialog.accept())
        active_card.get_by_role('button', name='Disable access').click()
        active.refresh_from_db()
        active.studentprofile.refresh_from_db()
        self.assertFalse(active.is_active)
        self.assertEqual(active.studentprofile.staff_access_status, 'disabled')

        self.page.locator('[data-staff-card][data-search*="activecard"]').get_by_role(
            'button',
            name='Reactivate account',
        ).click()
        active.refresh_from_db()
        active.studentprofile.refresh_from_db()
        self.assertTrue(active.is_active)
        self.assertEqual(active.studentprofile.staff_access_status, 'active')

    def test_live_retry_status_stays_off_top_nav_and_message_icon_remains_right(self):
        student = create_student('topnavstudent')
        counselor = create_counselor('topnavcounselor')
        teacher = create_student('topnavteacher')
        teacher.studentprofile.is_teacher = True
        teacher.studentprofile.is_teacher_approved = True
        teacher.studentprofile.save(update_fields=['is_teacher', 'is_teacher_approved'])
        for user in (student, teacher, counselor):
            self.login_as(user.username)
            for width in (320, 768, 1440):
                with self.subTest(role=user.username, width=width):
                    self.page.set_viewport_size({'width': width, 'height': 844})
                    self.page.goto(f'{self.live_server_url}/more/')
                    self.context.set_offline(True)
                    self.page.wait_for_timeout(200)
                    self.assertEqual(self.page.locator('.top-nav [role="status"]').count(), 0)
                    self.context.set_offline(False)
                    positions = self.page.evaluate('''() => {
                        const message = document.querySelector('#live-messages-link').getBoundingClientRect();
                        const brand = document.querySelector('.top-nav .brand').getBoundingClientRect();
                        const nav = document.querySelector('.top-nav').getBoundingClientRect();
                        return {messageLeft: message.left, messageRight: message.right,
                                brandRight: brand.right, navRight: nav.right};
                    }''')
                    self.assertGreater(positions['messageLeft'], positions['brandRight'], positions)
                    self.assertLessEqual(positions['navRight'] - positions['messageRight'], 16, positions)

    def test_counselor_navigation_links_availability_and_top_messages(self):
        counselor = create_counselor('browsernavcounselor')
        self.login_as(counselor.username)
        bottom = self.page.get_by_role('navigation', name='Primary navigation')
        self.assertEqual(bottom.get_by_role('link', name='Messages').count(), 0)
        availability = bottom.get_by_role('link', name='Availability')
        self.assertTrue(availability.is_visible())
        self.assertEqual(availability.locator('use').get_attribute('href'), '#icon-calendar')
        self.assertTrue(self.page.locator('.top-nav').get_by_role('link', name='Messages').is_visible())
        availability.click()
        self.page.wait_for_url(f'{self.live_server_url}/counselor/availability/')
        self.page.locator('.top-nav').get_by_role('link', name='Messages').click()
        self.page.wait_for_url(f'{self.live_server_url}/counselor/messages/')

    def test_mobile_availability_calendar_fits_viewport(self):
        counselor = create_counselor('calendarwidthcounselor')
        self.login_as(counselor.username)
        for width in (320, 390, 700, 768):
            with self.subTest(width=width):
                self.page.set_viewport_size({'width': width, 'height': 844})
                self.page.goto(f'{self.live_server_url}/counselor/availability/')
                measurements = self.page.evaluate('''() => ({
                    width: window.innerWidth,
                    scrollWidth: document.documentElement.scrollWidth,
                    calendarRight: document.querySelector('.schedule-calendar').getBoundingClientRect().right,
                })''')
                self.assertLessEqual(measurements['scrollWidth'], measurements['width'], measurements)
                self.assertLessEqual(measurements['calendarRight'], measurements['width'], measurements)

    def test_live_messages_update_both_sides_without_refresh_and_recover(self):
        counselor = create_counselor('livebrowsercounselor')
        student = create_student('livebrowserstudent')
        counselor_context = self.browser.new_context(viewport={'width': 390, 'height': 844})
        counselor_page = counselor_context.new_page()
        try:
            self.login_as(student.username)
            self.page.goto(f'{self.live_server_url}/counselor/messages/counselor/{counselor.id}/')
            counselor_page.goto(f'{self.live_server_url}/accounts/login/')
            counselor_page.locator('#id_username').fill(counselor.username)
            counselor_page.locator('#id_password').fill('StrongPass123!')
            counselor_page.get_by_role('button', name='Log in').click()
            counselor_page.goto(f'{self.live_server_url}/counselor/messages/student/{student.id}/')
            self.page.locator('textarea[name="message"]').fill('Live student <test>')
            self.page.get_by_role('button', name='Send message').click()
            counselor_page.get_by_text('Live student <test>', exact=True).wait_for(timeout=15000)
            self.assertIn('chat-row--incoming', counselor_page.locator('.chat-row').filter(has_text='Live student <test>').get_attribute('class'))
            counselor_page.locator('textarea[name="body"]').fill('Live counselor reply')
            counselor_page.get_by_role('button', name='Send message').click()
            self.page.get_by_text('Live counselor reply', exact=True).wait_for(timeout=15000)
            self.assertIn('chat-row--incoming', self.page.locator('.chat-row').filter(has_text='Live counselor reply').get_attribute('class'))
            self.assertEqual(self.page.get_by_text('Live counselor reply', exact=True).count(), 1)
            self.page.get_by_role('button', name='Refresh messages').wait_for()
            self.context.set_offline(True)
            self.page.locator('[role="status"]').filter(has_text='Retrying').wait_for(timeout=15000)
            counselor_page.locator('textarea[name="body"]').fill('After reconnect')
            counselor_page.get_by_role('button', name='Send message').click()
            self.page.get_by_role('button', name='Refresh messages').click()
            self.context.set_offline(False)
            self.page.get_by_role('button', name='Refresh messages').click()
            self.page.get_by_text('After reconnect', exact=True).wait_for(timeout=15000)
            self.assertEqual(self.page.get_by_text('After reconnect', exact=True).count(), 1)
        finally:
            counselor_context.close()

    def test_live_message_poll_interval_is_three_seconds(self):
        counselor = create_counselor('liveintervalcounselor')
        student = create_student('liveintervalstudent')
        self.login_as(student.username)
        self.page.goto(f'{self.live_server_url}/counselor/messages/counselor/{counselor.id}/')
        self.page.wait_for_function('''() => performance.getEntriesByType('resource')
            .filter(entry => entry.name.includes('/counselor/messages/updates/')).length >= 2''', timeout=10000)
        interval = self.page.evaluate('''() => {
            const requests = performance.getEntriesByType('resource')
                .filter(entry => entry.name.includes('/counselor/messages/updates/'));
            return requests[1].startTime - requests[0].startTime;
        }''')
        self.assertGreaterEqual(interval, 2900)
        self.assertLess(interval, 4500)

    def test_live_inbox_and_unread_badge_update_without_refresh(self):
        counselor = create_counselor('liveinboxcounselor')
        student = create_student('liveinboxstudent')
        counselor_context = self.browser.new_context()
        counselor_page = counselor_context.new_page()
        try:
            self.login_as(student.username)
            self.page.goto(f'{self.live_server_url}/counselor/messages/counselor/{counselor.id}/')
            self.page.goto(f'{self.live_server_url}/counselor/messages/')
            counselor_page.goto(f'{self.live_server_url}/accounts/login/')
            counselor_page.locator('#id_username').fill(counselor.username)
            counselor_page.locator('#id_password').fill('StrongPass123!')
            counselor_page.get_by_role('button', name='Log in').click()
            counselor_page.goto(f'{self.live_server_url}/counselor/messages/student/{student.id}/')
            counselor_page.locator('textarea[name="body"]').fill('Inbox live update')
            counselor_page.get_by_role('button', name='Send message').click()
            self.page.locator('#live-message-list').get_by_text('Inbox live update').wait_for(timeout=15000)
            self.page.locator('#live-messages-link .top-nav__badge').wait_for(timeout=15000)
            self.page.get_by_role('link', name=counselor.username).click()
            self.page.get_by_text('Inbox live update', exact=True).wait_for(timeout=10000)
            self.page.locator('#live-messages-link .top-nav__badge').wait_for(state='detached', timeout=15000)
        finally:
            counselor_context.close()

    def test_mobile_staff_registration_and_admin_approval(self):
        from django.contrib.auth import get_user_model

        create_support_admin()
        self.page.goto(f'{self.live_server_url}/accounts/register/')
        self.assertTrue(self.page.get_by_label('Account type').is_visible())
        self.assertEqual(self.page.get_by_role('button', name='Choose account type').count(), 0)
        self.page.get_by_label('Account type').select_option('teacher')
        self.page.wait_for_url('**/accounts/register/?role=teacher')
        self.assertEqual(self.page.locator('#id_year_level').count(), 0)
        for role in ('teacher', 'counselor'):
            if role == 'counselor':
                self.page.goto(f'{self.live_server_url}/accounts/register/')
                self.page.get_by_label('Account type').select_option(role)
                self.page.wait_for_url('**/accounts/register/?role=counselor')
            self.page.locator('#id_username').fill(f'Browser {role}')
            self.page.locator('#id_first_name').fill('Browser')
            self.page.locator('#id_last_name').fill('Staff')
            self.page.locator('#id_email').fill(f'{role}@example.com')
            self.page.locator('#id_phone_number').fill('123456')
            self.page.locator('#id_program').fill('Guidance')
            self.page.locator('#id_password1').fill('StrongPass123!')
            self.page.locator('#id_password2').fill('StrongPass123!')
            self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 390)
            self.page.get_by_role('button', name='Register', exact=True).click()
            self.page.wait_for_url('**/accounts/verification-sent/')
            staff = get_user_model().objects.get(username=f'Browser {role}')
            self.assertFalse(staff.is_active)

            self.page.goto(self.verification_url_for(staff.username))
            self.assertTrue(self.page.get_by_text(
                'Your email is verified. Your account is waiting for counselor administrator approval.',
                exact=True,
            ).is_visible())
            staff.refresh_from_db()
            self.assertIsNotNone(staff.studentprofile.email_verified_at)

            self.page.goto(f'{self.live_server_url}/accounts/login/')
            self.page.locator('#id_username').fill(staff.username)
            self.page.locator('#id_password').fill('WrongPass123!')
            self.page.get_by_role('button', name='Log in').click()
            self.assertTrue(self.page.get_by_text('Please enter a correct', exact=False).is_visible())
            self.page.locator('#id_password').fill('StrongPass123!')
            self.page.get_by_role('button', name='Log in').click()
            self.assertTrue(self.page.get_by_text(
                'Your email is verified, but this staff account is awaiting administrator approval.',
                exact=True,
            ).is_visible())
            self.login_as('counselor_admin')
            self.page.get_by_role('link', name='Manage staff approvals').click()
            approval_card = self.page.locator('[data-staff-card]').filter(has_text=staff.username)
            with self.page.expect_navigation():
                approval_card.get_by_role('button', name='Approve account').click()
            staff.refresh_from_db()
            self.assertTrue(staff.is_active)
            self.login_as(staff.username)
            self.assertTrue(self.page.get_by_role('link', name='More').first.is_visible())

    def test_browser_high_checkin_without_active_counselors(self):
        from django.contrib.auth import get_user_model
        from counselor.models import StudentContactRequest

        get_user_model().objects.filter(studentprofile__is_counselor=True).update(is_active=False)
        student = create_student('browsernoavailablecounselor')
        self.login_as(student.username)
        self.page.goto(f'{self.live_server_url}/intake/new/')
        for index in range(1, 23):
            self.page.locator(f'input[name="q{index}"]').nth(4).check()
        self.assertTrue(self.page.get_by_role('heading', name='Anything else you would like to share?').is_visible())
        self.page.get_by_role('button', name='Submit').click()
        self.page.wait_for_url(f'{self.live_server_url}/intake/result/')
        self.assertTrue(self.page.get_by_role('heading', name='Possible next support level').is_visible())
        self.assertTrue(
            self.page.get_by_text(
                'Complete at least 2 Wellbeing Checks to see an estimated result',
                exact=True,
            ).is_visible()
        )
        self.assertTrue(self.page.get_by_text('No counselor is currently assigned to your request.', exact=False).is_visible())
        self.page.get_by_role('link', name='Notifications').click()
        notice = self.page.locator('.result-card').filter(has_text='Urgent support follow-up')
        self.assertTrue(notice.get_by_text('No counselor is currently available', exact=False).is_visible())
        thread = StudentContactRequest.objects.get(student=student)
        self.assertIsNone(thread.assigned_counselor_id)
        notice.get_by_role('button', name='Open and mark as read').click()
        self.page.wait_for_url(f'{self.live_server_url}/counselor/contact/?request_id={thread.pk}')
        self.assertTrue(self.page.get_by_role('heading', name='Your support request').is_visible())

    def test_error_page_after_service_worker_takes_control(self):
        self.page.goto(f'{self.live_server_url}/')
        self.page.wait_for_function('''async () => {
            const registration = await navigator.serviceWorker.ready;
            return Boolean(registration.active);
        }''')
        self.page.reload()
        self.page.wait_for_function('() => Boolean(navigator.serviceWorker.controller)')
        response = self.page.goto(f'{self.live_server_url}/accounts/register/?role=invalid')
        self.assertEqual(response.status, 400)
        self.assertTrue(self.page.get_by_role('heading', name='Invalid request').is_visible())
        self.page.get_by_role('link', name='Back to home').click()
        self.page.wait_for_url(f'{self.live_server_url}/')

    def test_mobile_urgent_sources_and_filters_open_exact_conversations(self):
        from counselor.models import StudentContactRequest

        counselor = create_counselor('browserurgentcounselor')
        request_student = create_student('browserurgentrequest')
        chat_student = create_student('browserurgentchat')
        checkin_student = create_student('browserhighcheckin')

        self.login_as(request_student.username)
        self.page.goto(f'{self.live_server_url}/counselor/urgent-help/')
        self.page.locator('textarea[name="message"]').fill('Urgent request from form')
        self.page.get_by_role('button', name='Send urgent request').click()
        request = StudentContactRequest.objects.get(student=request_student)

        self.login_as(chat_student.username)
        self.page.goto(f'{self.live_server_url}/counselor/messages/counselor/{counselor.id}/')
        self.page.get_by_role('button', name='Urgent help needed').click()
        chat = StudentContactRequest.objects.get(student=chat_student, assigned_counselor=counselor)

        self.login_as(checkin_student.username)
        self.page.goto(f'{self.live_server_url}/intake/new/')
        with patch('intake.views.random.choice', return_value=counselor):
            for start, end in ((1, 7), (8, 12), (13, 18), (19, 22)):
                for index in range(start, end + 1):
                    self.page.locator(f'input[name="q{index}"]').nth(4).check()
                self.page.get_by_role('button', name='Submit' if end == 22 else 'Next').click()
            self.page.wait_for_url(f'{self.live_server_url}/intake/result/')
        checkin = StudentContactRequest.objects.get(student=checkin_student, assigned_counselor=counselor)

        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/dashboard/')
        self.page.get_by_label('Section').select_option('urgent')
        self.page.get_by_label('Support level').select_option('High')
        urgent_section = self.page.locator('[data-section="urgent"]')
        for student in (request_student, chat_student, checkin_student):
            self.assertTrue(urgent_section.locator('[data-filter-item]').filter(has_text=student.username).is_visible())
        self.assertFalse(self.page.locator('[data-section="attention"]').is_visible())
        self.page.get_by_label('Support level').select_option('Moderate')
        self.assertFalse(urgent_section.is_visible())
        self.assertTrue(self.page.locator('.filter-empty').is_visible())
        self.page.get_by_role('button', name='Reset').click()
        self.assertTrue(urgent_section.is_visible())

        for student, thread in ((request_student, request), (chat_student, chat), (checkin_student, checkin)):
            self.page.goto(f'{self.live_server_url}/counselor/dashboard/')
            self.page.get_by_label('Section').select_option('urgent')
            self.page.get_by_label('Support level').select_option('High')
            row = self.page.locator('[data-section="urgent"] [data-filter-item]').filter(has_text=student.username)
            row.locator('button').click()
            self.page.wait_for_url(f'{self.live_server_url}/counselor/contact/{thread.id}/')
            self.assertIn(student.username, self.page.locator('.chat-room__header').inner_text())
            if student == checkin_student:
                self.page.goto(f'{self.live_server_url}/counselor/dashboard/')
                self.assertFalse(self.page.locator('[data-section="urgent"] [data-filter-item]').filter(has_text=student.username).count())
                self.assertFalse(self.page.locator('[data-section="attention"] [data-filter-item]').filter(has_text=student.username).count())

    def test_mobile_conversation_bubbles_switch_sides_for_both_roles(self):
        counselor = create_counselor('bubblescounselor')
        student = create_student('bubblesstudent')
        self.login_as(student.username)
        self.page.goto(f'{self.live_server_url}/counselor/messages/counselor/{counselor.id}/')
        self.page.locator('textarea[name="message"]').fill('Student message for alignment')
        self.page.get_by_role('button', name='Send message').click()

        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/messages/student/{student.id}/')
        self.page.locator('textarea[name="body"]').fill('Counselor message for alignment')
        self.page.get_by_role('button', name='Send message').click()
        for role, name in (('counselor', counselor.username), ('student', student.username)):
            self.login_as(name)
            url = (f'/counselor/messages/student/{student.id}/' if role == 'counselor'
                   else f'/counselor/messages/counselor/{counselor.id}/')
            self.page.goto(self.live_server_url + url)
            self.page.wait_for_timeout(300)
            refresh_button = self.page.get_by_role('button', name='Refresh messages')
            self.assertTrue(refresh_button.is_visible())
            actions = self.page.locator('.chat-room__header-actions')
            actions_box = actions.bounding_box()
            self.assertLessEqual(actions_box['x'] + actions_box['width'], 390)
            if role == 'student':
                urgent_button = self.page.get_by_role('button', name='Urgent help needed')
                self.assertTrue(urgent_button.is_visible())
                self.assertEqual(
                    urgent_button.locator('xpath=../..').get_attribute('class'),
                    'chat-room__header-actions',
                )
            student_row = self.page.locator('.chat-row').filter(has_text='Student message for alignment')
            counselor_row = self.page.locator('.chat-row').filter(has_text='Counselor message for alignment')
            self.assertIn('chat-row--outgoing' if role == 'student' else 'chat-row--incoming', student_row.get_attribute('class'))
            self.assertIn('chat-row--outgoing' if role == 'counselor' else 'chat-row--incoming', counselor_row.get_attribute('class'))
            student_box = student_row.locator('.chat-bubble').bounding_box()
            counselor_box = counselor_row.locator('.chat-bubble').bounding_box()
            if role == 'student':
                self.assertGreater(student_box['x'], counselor_box['x'])
            else:
                self.assertGreater(counselor_box['x'], student_box['x'])

    def test_mobile_attention_review_preserves_history_and_updates_team_queue(self):
        counselor = create_counselor('browserreviewcounselor')
        elevated = create_student('browserelevated')
        urgent = create_student('browserlegacyurgent')
        _, elevated_result = create_result_for_student(elevated, stress_level='Moderate')
        _, urgent_result = create_result_for_student(urgent, stress_level='High')
        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/dashboard/')
        urgent_section = self.page.locator('[data-section="urgent"]')
        attention = self.page.locator('[data-section="attention"]')
        self.assertTrue(urgent_section.locator('[data-filter-item]').filter(has_text=urgent.username).is_visible())
        self.assertTrue(attention.locator('[data-filter-item]').filter(has_text=urgent.username).is_visible())
        self.page.get_by_label('Section').select_option('attention')
        self.page.get_by_label('Support level').select_option('Moderate')
        self.assertTrue(attention.locator('[data-filter-item]').filter(has_text=elevated.username).is_visible())
        self.assertFalse(attention.locator('[data-filter-item]').filter(has_text=urgent.username).is_visible())
        self.page.get_by_role('button', name='Reset').click()
        attention.locator('[data-filter-item]').filter(has_text=elevated.username).get_by_role('button', name='Mark reviewed').click()
        self.assertFalse(attention.locator('[data-filter-item]').filter(has_text=elevated.username).count())
        urgent_section.locator('[data-filter-item]').filter(has_text=urgent.username).get_by_role('button', name='Open conversation').click()
        self.page.wait_for_url(f'{self.live_server_url}/counselor/messages/student/{urgent.id}/')
        self.page.goto(f'{self.live_server_url}/counselor/dashboard/')
        self.assertFalse(self.page.locator('[data-section="urgent"] [data-filter-item]').filter(has_text=urgent.username).count())
        self.assertFalse(self.page.locator('[data-section="attention"] [data-filter-item]').filter(has_text=urgent.username).count())
        elevated_result.refresh_from_db()
        urgent_result.refresh_from_db()
        self.assertIsNone(elevated_result.archived_at)
        self.assertIsNone(urgent_result.archived_at)

    def test_teacher_referral_card_shows_student_details_and_action(self):
        from counselor.models import TeacherReferral

        counselor = create_counselor('browserreferralcounselor')
        student = create_student('browserreferralstudent')
        teacher = create_student('browserreferralteacher')
        teacher.studentprofile.is_teacher = True
        teacher.studentprofile.save(update_fields=['is_teacher'])
        reason = 'Needs support managing upcoming deadlines.'
        TeacherReferral.objects.create(student=student, teacher=teacher, reason=reason)

        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/dashboard/')
        card = self.page.locator('[data-section="referrals"] [data-filter-item]').filter(has_text=student.username)

        self.assertTrue(card.is_visible())
        self.assertTrue(card.get_by_text('Teacher referral').is_visible())
        self.assertTrue(card.get_by_text('Referred by').is_visible())
        self.assertTrue(card.get_by_text(teacher.username).is_visible())
        self.assertTrue(card.get_by_text(reason).is_visible())
        self.assertTrue(card.get_by_role('button', name='Open conversation').is_visible())

    def test_mobile_month_calendar_create_and_book_future_slot(self):
        counselor = create_counselor('browsercalendarcounselor')
        student = create_student('browsercalendarstudent')
        future = (timezone.localdate().replace(day=1) + timedelta(days=65)).replace(day=15)
        month = future.strftime('%Y-%m')
        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/availability/')
        self.page.get_by_role('link', name='Next month').click()
        self.page.get_by_role('link', name='Next month').click()
        self.page.locator(f'.month-calendar__day[href*="date={future.isoformat()}"]').click()
        self.page.get_by_role('button', name='Add availability').click()
        self.page.locator('#id_availability-start_time').fill('15:00')
        self.page.locator('#id_availability-end_time').fill('14:00')
        self.page.get_by_role('button', name='Add availability', exact=True).last.click()
        self.assertTrue(self.page.locator('#availability-modal').is_visible())
        self.assertIn('end time must be after', self.page.locator('#availability-modal').inner_text())
        self.page.locator('#id_availability-start_time').fill('13:00')
        self.page.locator('#id_availability-end_time').fill('14:00')
        self.page.get_by_role('button', name='Add availability', exact=True).last.click()
        self.assertIn('1:00 PM to 2:00 PM', self.page.locator('.month-calendar__details').inner_text())

        self.login_as(student.username)
        self.page.goto(f'{self.live_server_url}/counselor/appointments/?month={month}&date={future.isoformat()}&counselor_id={counselor.id}')
        self.assertIn('1:00 PM to 2:00 PM', self.page.locator('.month-calendar__details').inner_text())
        self.page.get_by_role('button', name='Book slot').click()
        self.page.wait_for_url(f'{self.live_server_url}/counselor/appointments/mine/')
        self.page.goto(f'{self.live_server_url}/counselor/appointments/?month={month}&date={future.isoformat()}&counselor_id={counselor.id}')
        self.assertIn('Unavailable', self.page.locator('.month-calendar__details').inner_text())
        self.assertNotIn('Booked', self.page.locator('.schedule-calendar__legend').inner_text())
        booked_dot_color = self.page.locator('.schedule-dot--booked').first.evaluate(
            "element => getComputedStyle(element).backgroundColor"
        )
        self.assertEqual(booked_dot_color, 'rgb(217, 119, 119)')
        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/availability/?month={month}&date={future.isoformat()}')
        self.assertIn(student.username, self.page.locator('.month-calendar__details').inner_text())
        self.assertIn('Unavailable', self.page.locator('.schedule-calendar__legend').inner_text())
        self.assertFalse(self.page.evaluate('document.documentElement.scrollWidth > window.innerWidth'))

    def test_mobile_booked_slot_change_and_cancellation(self):
        from datetime import datetime, time
        from counselor.models import AppointmentBooking, CounselorAvailability

        counselor = create_counselor('browsereditslot')
        student = create_student('browsereditslotstudent')
        day = timezone.localdate() + timedelta(days=8)
        rule = CounselorAvailability.objects.create(
            counselor=counselor, weekday=day.weekday(), effective_from=day, effective_until=day,
            start_time=time(13), end_time=time(14),
        )
        starts = timezone.make_aware(datetime.combine(day, time(13)))
        booking = AppointmentBooking.objects.create(
            student=student, counselor=counselor, availability=rule,
            starts_at=starts, ends_at=starts + timedelta(hours=1),
        )
        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/availability/?month={day:%Y-%m}&date={day.isoformat()}')
        self.page.get_by_role('link', name='Edit or delete').click()
        self.page.get_by_label('Start time').fill('15:00')
        self.page.get_by_label('End time').fill('14:00')
        self.page.once('dialog', lambda dialog: dialog.accept())
        self.page.get_by_role('button', name='Save time').click()
        self.assertIn('end must be after', self.page.locator('.errorlist').inner_text())
        self.page.get_by_label('End time').fill('16:00')
        self.page.once('dialog', lambda dialog: dialog.accept())
        self.page.get_by_role('button', name='Save time').click()
        self.assertIn('3:00 PM to 4:00 PM', self.page.locator('.month-calendar__details').inner_text())
        self.assertFalse(self.page.evaluate('document.documentElement.scrollWidth > window.innerWidth'))
        self.login_as(student.username)
        self.page.goto(f'{self.live_server_url}/counselor/appointments/mine/')
        self.assertIn('3:00 PM to 4:00 PM', self.page.locator('body').inner_text())
        self.page.goto(f'{self.live_server_url}/counselor/messages/counselor/{counselor.pk}/')
        self.assertIn('It remains booked', self.page.locator('body').inner_text())
        self.login_as(counselor.username)
        self.page.goto(f'{self.live_server_url}/counselor/availability/?month={day:%Y-%m}&date={day.isoformat()}')
        self.page.get_by_role('link', name='Edit or delete').click()
        self.page.once('dialog', lambda dialog: dialog.accept())
        self.page.get_by_role('button', name='Delete slot').click()
        booking.refresh_from_db()
        self.assertEqual(booking.status, AppointmentBooking.Status.CANCELLED)
        self.login_as(student.username)
        self.page.goto(f'{self.live_server_url}/counselor/messages/counselor/{counselor.pk}/')
        self.assertIn('Please book another available slot', self.page.locator('body').inner_text())

    def test_public_home_page_renders_on_mobile(self):
        self.page.goto(f'{self.live_server_url}/')
        page_text = ' '.join(self.page.locator('body').inner_text().split())
        self.assertIn('Start a Wellbeing Check.', page_text)
        self.assertFalse(self.page.locator('.bottom-nav').count())
        self.assertFalse(self.page.locator('#nav-toggle').count())
        self.assertFalse(self.page.get_by_role('link', name='About').count())
        self.assertFalse(self.page.get_by_role('link', name='How To').count())
        self.assertIn('About the platform', self.page.locator('body').inner_text())
        self.assertIn('How to use it', self.page.locator('body').inner_text())

    def test_student_browser_flow_from_register_to_logout(self):
        username = 'browserstudent'
        self.page.goto(f'{self.live_server_url}/accounts/register/')
        self.page.locator('input[name="username"]').fill(username)
        self.page.locator('input[name="email"]').fill(f'{username}@example.com')
        self.page.locator('input[name="password1"]').fill('StrongPass123!')
        self.page.locator('input[name="password2"]').fill('StrongPass123!')
        self.assertFalse(self.page.locator('#strand-field').is_visible())
        self.page.locator('select[name="year_level"]').select_option('11')
        self.assertTrue(self.page.locator('#strand-field').is_visible())
        self.page.locator('select[name="program"]').select_option('STEM')
        self.page.locator('select[name="year_level"]').select_option('10')
        self.assertFalse(self.page.locator('#strand-field').is_visible())
        self.page.locator('select[name="year_level"]').select_option('11')
        self.page.locator('select[name="program"]').select_option('STEM')
        self.page.get_by_role('button', name='Register').click()
        self.page.wait_for_url(f'{self.live_server_url}/accounts/verification-sent/')
        self.page.goto(self.verification_url_for(username))
        self.assertTrue(self.page.get_by_role('heading', name='Email verified').is_visible())
        self.login_as(username)

        self.page.goto(f'{self.live_server_url}/intake/new/')
        reminder_text = self.page.locator('.soft-reminder').first.inner_text()
        self.assertIn('We recommend completing a Wellbeing Check twice a week', reminder_text)
        self.assertEqual(self.page.locator('input[name="supporting_file"]').count(), 0)
        self.assertNotIn('Use this scale for every question', self.page.locator('body').inner_text())
        self.assertNotIn('Research behind these questions', self.page.locator('body').inner_text())
        self.assertTrue(self.page.locator('.intake-progress').is_visible())
        self.assertEqual(
            self.page.locator('.intake-progress').evaluate('(element) => getComputedStyle(element).position'),
            'static',
        )
        self.assertTrue(self.page.get_by_role('button', name='Next').is_visible())
        self.assertFalse(self.page.get_by_role('button', name='Back').is_visible())
        self.assertEqual(self.page.locator('.intake-question:visible').count(), 1)
        self.assertIn('Question 1 of 22', self.page.locator('#intake-step-label').inner_text())

        self.page.get_by_role('button', name='Next').click()
        self.assertIn('Question 2 of 22', self.page.locator('#intake-step-label').inner_text())
        self.assertTrue(self.page.get_by_role('button', name='Back').is_visible())
        self.assertEqual(self.page.locator('.intake-question:visible').count(), 1)
        self.page.get_by_role('button', name='Back').click()
        self.page.locator('input[name="q1"]').nth(4).check()
        self.assertIn('Question 2 of 22', self.page.locator('#intake-step-label').inner_text())
        self.page.get_by_role('button', name='Back').click()
        self.assertTrue(self.page.locator('input[name="q1"]:checked').count())
        self.page.get_by_role('button', name='Next').click()

        for _ in range(2, 23):
            self.page.get_by_role('button', name='Next').click()
        self.page.get_by_role('button', name='Submit').click()
        self.assertIn('Question 2 of 22', self.page.locator('#intake-step-label').inner_text())
        self.assertEqual(self.page.locator('.intake-question:visible').count(), 1)
        for index in range(2, 23):
            self.page.locator(f'input[name="q{index}"]').nth(4).check()
        self.assertTrue(self.page.get_by_role('heading', name='Anything else you would like to share?').is_visible())
        self.page.get_by_role('button', name='Submit').click()
        self.page.wait_for_url(f'{self.live_server_url}/intake/result/')
        self.assertIn('Your latest result', self.page.locator('body').inner_text())

        self.page.goto(f'{self.live_server_url}/intake/history/')
        self.assertIn('Your progress', self.page.locator('body').inner_text())
        self.assertIn('High', self.page.locator('body').inner_text())

        self.open_mobile_menu()
        self.page.get_by_role('button', name='Logout').click()
        self.page.wait_for_url(f'{self.live_server_url}/')
        self.assertIn('Create an account', self.page.locator('body').inner_text())

        self.page.goto(f'{self.live_server_url}/intake/new/')
        self.page.wait_for_url(f'{self.live_server_url}/accounts/login/?next=/intake/new/')

    def test_counselor_browser_flow_dashboard_and_detail(self):
        counselor = create_counselor('browsercounselor')
        student = create_student('browserrisk', program='CS', year_level='2')
        create_result_for_student(student, stress_level='High', days_ago=1)

        self.page.goto(f'{self.live_server_url}/accounts/login/')
        self.page.locator('input[name="username"]').fill(counselor.username)
        self.page.locator('input[name="password"]').fill('StrongPass123!')
        self.page.get_by_role('button', name='Log in').click()
        self.page.wait_for_url(f'{self.live_server_url}/')

        self.page.goto(f'{self.live_server_url}/counselor/dashboard/')
        self.assertIn('Student support', self.page.locator('body').inner_text())
        self.assertIn('browserrisk', self.page.locator('body').inner_text())

        self.assertFalse(self.page.get_by_role('link', name='View full history').count())

    def test_counselor_chat_looks_like_a_messenger_thread(self):
        counselor = create_counselor('browserchatcounselor')
        student = create_student('browserchatstudent', program='Psychology', year_level='2')

        self.page.goto(f'{self.live_server_url}/accounts/login/')
        self.page.locator('input[name="username"]').fill(student.username)
        self.page.locator('input[name="password"]').fill('StrongPass123!')
        self.page.get_by_role('button', name='Log in').click()
        self.page.wait_for_url(f'{self.live_server_url}/')

        self.page.goto(f'{self.live_server_url}/counselor/contact/')
        self.page.locator('textarea[name="message"]').fill('I need help figuring out my schedule.')
        self.page.get_by_role('button', name='Send message').click()

        self.assertGreater(self.page.locator('.chat-row--outgoing').count(), 0)

        messages = self.page.locator('#chat-messages')
        outgoing_bubble = self.page.locator('.chat-row--outgoing .chat-bubble').first
        messages_box = messages.bounding_box()
        outgoing_box = outgoing_bubble.bounding_box()
        self.assertIsNotNone(messages_box)
        self.assertIsNotNone(outgoing_box)
        self.assertGreater(outgoing_box['x'], messages_box['x'] + (messages_box['width'] * 0.35))

        thread = student.contact_requests.first()
        self.context.clear_cookies()

        self.page.goto(f'{self.live_server_url}/accounts/login/')
        self.page.locator('input[name="username"]').fill(counselor.username)
        self.page.locator('input[name="password"]').fill('StrongPass123!')
        self.page.get_by_role('button', name='Log in').click()
        self.page.wait_for_url(f'{self.live_server_url}/')

        self.page.goto(f'{self.live_server_url}/counselor/contact/{thread.id}/')
        self.page.get_by_role('button', name='Claim request').click()
        self.page.wait_for_url(f'{self.live_server_url}/counselor/contact/{thread.id}/')
        incoming_bubble = self.page.locator('.chat-row--incoming .chat-bubble').first
        incoming_box = incoming_bubble.bounding_box()
        messages_box = self.page.locator('#chat-messages').bounding_box()
        self.assertIsNotNone(incoming_box)
        self.assertIsNotNone(messages_box)
        self.assertLess(incoming_box['x'], messages_box['x'] + (messages_box['width'] * 0.45))

        self.page.locator('textarea[name="body"]').fill('I can help you plan a schedule that works better.')
        self.page.get_by_role('button', name='Send reply').click()
        self.page.wait_for_url(f'{self.live_server_url}/counselor/contact/{thread.id}/')

        outgoing_reply = self.page.locator('.chat-row--outgoing .chat-bubble').last
        reply_box = outgoing_reply.bounding_box()
        messages_box = self.page.locator('#chat-messages').bounding_box()
        self.assertIsNotNone(reply_box)
        self.assertIsNotNone(messages_box)
        self.assertGreater(reply_box['x'], messages_box['x'] + (messages_box['width'] * 0.35))
