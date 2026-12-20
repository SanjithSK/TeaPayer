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

application = ProtocolTypeRouter(
    {
        "http": django_asgi_app,
        "websocket": AllowedHostsOriginValidator(
            AuthMiddlewareStack(
                URLRouter(tea.routing.websocket_urlpatterns)
            )
        ),
    }
)
