from django.urls import path
from . import views

app_name = "analytics"

urlpatterns = [
    path("login/", views.dashboard_login, name="login"),
    path("logout/", views.dashboard_logout, name="logout"),
    path("", views.overview, name="overview"),
    path("search/", views.global_search, name="search"),
    path("users/", views.users_list, name="users"),
    path("users/<int:user_id>/", views.user_detail, name="user_detail"),
    path("groups/", views.groups_list, name="rooms"),
    path("groups/<str:code>/", views.group_detail, name="room_detail"),
    path("catalog/", views.catalog, name="catalog"),
    path("suggestions/", views.suggestions_queue, name="suggestions"),
    path("polls/", views.polls_and_bills, name="polls"),
    path("analytics/", views.analytics_suite, name="analytics"),
    path("communication/", views.communication, name="communication"),
    path("health/", views.system_health, name="health"),
    path("audit/", views.audit_log_view, name="audit"),
    path("settings/", views.site_settings_view, name="settings"),
]
