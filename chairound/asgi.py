"""
ASGI config for ChaiRound project.
Routes HTTP requests to Django and WebSocket connections to Channels.
"""

import os

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "chairound.settings")

django_asgi_app = get_asgi_application()

import tea.routing  # noqa: E402


class NativeFriendlyOriginValidator:
    """
    Validate browser Origin headers against ALLOWED_HOSTS via
    AllowedHostsOriginValidator, while allowing native mobile apps
    (Android/iOS) that omit Origin and authenticate via JWT query param.
    """

    def __init__(self, application):
        self.application = application
        self.validator = AllowedHostsOriginValidator(application)

    async def __call__(self, scope, receive, send):
        headers = dict(scope.get("headers", []))
        if b"origin" not in headers:
            return await self.application(scope, receive, send)
        return await self.validator(scope, receive, send)


application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": NativeFriendlyOriginValidator(
            AuthMiddlewareStack(
                URLRouter(tea.routing.websocket_urlpatterns)
            )
        ),
    }
)
