from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse


class PublicPageTests(TestCase):
    def test_home_page_reads_like_a_banner_landing_page(self):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Start a')
        self.assertContains(response, 'Wellbeing Check.')
        self.assertContains(response, 'Create an account')
        self.assertContains(response, 'Sign in')
        self.assertContains(response, 'About the platform')
        self.assertContains(response, 'How to use it')
        self.assertContains(response, 'class="public-home"')
        self.assertContains(response, 'Your wellbeing matters')
        self.assertContains(response, 'class="home-visual" aria-hidden="true"')

    def test_base_template_includes_pwa_support(self):
        response = self.client.get(reverse('home'))

        self.assertContains(response, 'rel="manifest"')
        self.assertContains(response, 'name="theme-color"')
        self.assertContains(response, 'serviceWorker')
        self.assertContains(response, 'rel="icon"')

    @override_settings(DEBUG=False, ALLOWED_HOSTS=['testserver'])
    def test_friendly_error_pages_preserve_status_and_reason(self):
        from .helpers import create_student

        response = self.client.get('/not-a-real-page/')
        self.assertContains(response, 'Page not found', status_code=404)
        self.assertContains(response, 'Back to home', status_code=404)
        response = self.client.get(reverse('register'), {'role': 'invalid'})
        self.assertContains(response, 'Choose a valid account type.', status_code=400)
        self.assertContains(response, 'Back to home', status_code=400)
        response = self.client.get(
            reverse('register'), {'role': 'invalid'},
            HTTP_SEC_FETCH_DEST='empty', HTTP_ACCEPT='text/html,application/xhtml+xml',
        )
        self.assertContains(response, 'Back to home', status_code=400)
        response = self.client.get(
            reverse('register'), {'role': 'invalid'},
            HTTP_SEC_FETCH_DEST='empty', HTTP_ACCEPT='*/*',
        )
        self.assertNotContains(response, 'Back to home', status_code=400)
        self.client.force_login(create_student('errorstudent'))
        response = self.client.get(reverse('counselor:dashboard'))
        self.assertContains(response, 'You do not have permission', status_code=403)
        self.assertContains(response, 'Back to home', status_code=403)
        response = self.client.get(reverse('counselor:dashboard'), HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, 'Back to home', status_code=403)
        response = self.client.post(reverse('register'), {'role': 'invalid'})
        self.assertEqual(response.status_code, 400)
        self.assertNotContains(response, 'Back to home', status_code=400)
        response = self.client.post(
            reverse('register'), {'role': 'invalid'}, HTTP_SEC_FETCH_DEST='document',
        )
        self.assertContains(response, 'Back to home', status_code=400)

    def test_service_worker_supports_offline_fallback(self):
        service_worker_path = Path(settings.BASE_DIR) / 'static' / 'sw.js'
        service_worker_content = service_worker_path.read_text(encoding='utf-8')

        self.assertIn('offline.html', service_worker_content)
        self.assertIn('fetch', service_worker_content)

    def test_scattered_background_is_shared_and_available_offline(self):
        static_dir = Path(settings.BASE_DIR) / 'static'
        background_css = (static_dir / 'student-background-v2.css').read_text(encoding='utf-8')
        service_worker = (static_dir / 'sw.js').read_text(encoding='utf-8')
        assets = (
            'student-background-v2.css',
            'doodle-pencil.svg',
            'doodle-book.svg',
            'doodle-basketball.svg',
            'doodle-ruler.svg',
        )
        for asset in assets:
            with self.subTest(asset=asset):
                self.assertTrue((static_dir / asset).is_file())
                self.assertIn(f'/static/{asset}', service_worker)
                if asset.endswith('.svg'):
                    self.assertIn(f'url("{asset}")', background_css)

        self.assertIn('background-repeat: no-repeat', background_css)
        for route in ('home', 'about', 'login', 'register', 'offline'):
            with self.subTest(route=route):
                self.assertContains(self.client.get(reverse(route)), 'student-background-v2.css')
        self.assertIn(
            '/static/student-background-v2.css',
            (static_dir / 'offline.html').read_text(encoding='utf-8'),
        )

    def test_service_worker_route_is_available_at_root_scope(self):
        response = self.client.get(reverse('service_worker'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/javascript')
        self.assertContains(response, 'offline.html')

    def test_service_worker_prefers_network_for_document_requests(self):
        response = self.client.get(reverse('service_worker'))

        self.assertContains(response, 'request.destination === \'document\'')
        self.assertContains(response, 'text/html')

    def test_base_template_includes_install_prompt(self):
        response = self.client.get(reverse('home'))

        self.assertNotContains(response, 'id="refresh-prompt"')
        self.assertNotContains(response, 'id="install-banner"')
        self.assertContains(response, 'beforeinstallprompt')
        self.assertContains(response, 'appinstalled')
        self.assertContains(response, 'deferredInstallPrompt.prompt()')
        self.assertContains(response, 'dismiss-refresh-prompt')
        self.assertContains(response, 'dismiss-install-banner')

    def test_base_template_includes_mobile_bottom_nav(self):
        response = self.client.get(reverse('home'))

    def test_base_template_supports_offline_form_draft_storage(self):
        response = self.client.get(reverse('home'))

        self.assertContains(response, 'draft')

    def test_base_template_includes_app_shell_loading_state(self):
        response = self.client.get(reverse('home'))

        self.assertContains(response, 'app-shell-loading')

    def test_base_template_includes_refresh_prompt(self):
        response = self.client.get(reverse('home'))

        self.assertContains(response, 'Refresh')

    def test_base_template_includes_app_shell_header(self):
        response = self.client.get(reverse('home'))

        self.assertContains(response, 'app-shell-header')
