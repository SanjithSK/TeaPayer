from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from analytics import views as analytics_views
from . import page_views

dashboard_prefix = getattr(settings, "DASHBOARD_URL_PREFIX", "dashboard").strip("/") or "dashboard"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("_allauth/", include("allauth.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/", include("api.urls")),
    path("robots.txt", analytics_views.robots_txt, name="robots_txt"),
    # Django-rendered pages (Alpine.js + REST API)
    path("", page_views.home_page, name="home"),
    path("login/", page_views.login_page, name="login"),
    path("profile/", page_views.profile_page, name="profile"),
    path("privacy/", page_views.privacy_page, name="privacy"),
    path("polls/<int:poll_id>/", page_views.poll_by_id_page, name="poll_by_id"),
    path("bills/<int:bill_id>/split/", page_views.split_page, name="bill_split"),
    # Group routes (with /g/<code>/ aliases for existing links & emails)
    path("groups/<str:code>/", page_views.group_today_page, name="group_today"),
    path("groups/<str:code>/menu/", page_views.group_menu_page, name="group_menu"),
    path("groups/<str:code>/poll-times/", page_views.group_schedules_page, name="group_poll_times"),
    path("groups/<str:code>/schedules/", page_views.group_schedules_page, name="group_schedules"),
    path("groups/<str:code>/turns/", page_views.group_turns_page, name="group_turns"),
    path("groups/<str:code>/fairness/", page_views.group_turns_page, name="group_fairness"),
    path("groups/<str:code>/dues/", page_views.group_dues_page, name="group_dues"),
    path("groups/<str:code>/unpaid/", page_views.group_dues_page, name="group_unpaid"),
    path("groups/<str:code>/history/", page_views.group_history_page, name="group_history"),
    path("groups/<str:code>/settings/", page_views.group_settings_page, name="group_settings"),
    path("groups/<str:code>/info/", page_views.group_info_page, name="group_info"),
    path("groups/<str:code>/more/", page_views.group_more_page, name="group_more"),
    path("g/<str:code>/", page_views.group_today_page),
    path("g/<str:code>/menu/", page_views.group_menu_page),
    path("g/<str:code>/poll-times/", page_views.group_schedules_page),
    path("g/<str:code>/schedules/", page_views.group_schedules_page),
    path("g/<str:code>/turns/", page_views.group_turns_page),
    path("g/<str:code>/fairness/", page_views.group_turns_page),
    path("g/<str:code>/dues/", page_views.group_dues_page),
    path("g/<str:code>/unpaid/", page_views.group_dues_page),
    path("g/<str:code>/history/", page_views.group_history_page),
    path("g/<str:code>/settings/", page_views.group_settings_page),
    path("g/<str:code>/info/", page_views.group_info_page),
    path("g/<str:code>/more/", page_views.group_more_page),
    # Superadmin panel (404 for non-superusers)
    path(f"{dashboard_prefix}/", page_views.superadmin_page, {"section": "overview"}, name="sa_overview"),
    path(f"{dashboard_prefix}/<str:section>/", page_views.superadmin_page, name="sa_section"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
