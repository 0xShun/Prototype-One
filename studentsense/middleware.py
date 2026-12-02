from django.http import HttpResponseBadRequest, HttpResponseForbidden
from django.template.loader import render_to_string


class FriendlyPageErrorsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        destination = request.headers.get('Sec-Fetch-Dest', '')
        accepts_html = 'text/html' in request.headers.get('Accept', '')
        if (
            (request.method not in ('GET', 'HEAD') and destination != 'document')
            or (destination not in ('', 'document') and not (destination == 'empty' and accepts_html))
            or 'application/json' in request.headers.get('Accept', '')
            or not isinstance(response, (HttpResponseBadRequest, HttpResponseForbidden))
            or not response.get('Content-Type', '').startswith('text/html')
            or response.streaming
        ):
            return response
        message = response.content.decode(response.charset).strip()
        if not message or message.startswith('<'):
            return response
        response.content = render_to_string('error_page.html', {
            'error_title': 'Access denied' if response.status_code == 403 else 'Invalid request',
            'error_message': message,
        }, request=request)
        return response
