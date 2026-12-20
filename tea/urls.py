from django.urls import path
from . import views

app_name = "tea"

urlpatterns = [
    path("", views.home, name="home"),
    path("groups/create/", views.create_group, name="create_group"),
    path("join/", views.join_group, name="join_group"),
    path("join/<str:invite_code>/", views.join_group, name="join_invite"),
    path("g/<str:code>/", views.group_home, name="group_home"),
    path("g/<str:code>/poll/open/", views.poll_open_now, name="poll_open_now"),
    path("g/<str:code>/poll/skip/", views.poll_skip_today, name="poll_skip_today"),
    path("g/<str:code>/poll/extend/", views.poll_extend, name="poll_extend"),
    path("g/<str:code>/poll/close/", views.poll_close_now, name="poll_close_now"),
    path("g/<str:code>/poll/repick/", views.poll_repick, name="poll_repick"),
    path("g/<str:code>/pay/<int:payment_id>/mark/", views.payment_mark_paid, name="payment_mark_paid"),
    path("g/<str:code>/pay/<int:payment_id>/confirm/", views.payment_confirm, name="payment_confirm"),
    path("g/<str:code>/bill/<int:bill_id>/confirm-all/", views.payment_confirm_all, name="payment_confirm_all"),
    path("g/<str:code>/pay/<int:payment_id>/remind/", views.payment_remind, name="payment_remind"),
    path("g/<str:code>/fairness/", views.group_fairness, name="group_fairness"),
    path("g/<str:code>/unpaid/", views.group_unpaid, name="group_unpaid"),
    path("g/<str:code>/history/", views.group_history, name="group_history"),
    path("g/<str:code>/history/export/", views.group_history_csv, name="group_history_csv"),
    path("g/<str:code>/schedules/", views.group_schedules, name="group_schedules"),
    path("g/<str:code>/menu/", views.group_menu, name="group_menu"),
    path("g/<str:code>/settings/", views.group_settings, name="group_settings"),
]
