from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from analytics import views as analytics_views

dashboard_prefix = getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/") or "dashboard"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/allauth/", include("allauth.urls")),
    path("accounts/", include("accounts.urls")),
    path(f"{dashboard_prefix}/", include("analytics.urls")),
    path("privacy/", analytics_views.privacy_policy, name="privacy"),
    path("robots.txt", analytics_views.robots_txt, name="robots_txt"),
    path("", include("tea.urls")),
]
