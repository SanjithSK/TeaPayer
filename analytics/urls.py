from django.urls import path
from . import views

app_name = "analytics"

urlpatterns = [
    path("login/", views.dashboard_login, name="login"),
    path("logout/", views.dashboard_logout, name="logout"),
    path("", views.overview, name="overview"),
    path("audience/", views.audience, name="audience"),
    path("rooms/", views.rooms_list, name="rooms"),
    path("rooms/<str:code>/", views.room_detail_analytics, name="room_detail"),
    path("popular/", views.popular_choices, name="popular"),
    path("funnel/", views.funnel, name="funnel"),
    path("activity/", views.activity_feed, name="activity"),
    path("activity/json/", views.activity_feed_json, name="activity_json"),
    path("export/", views.export_csv, name="export"),
]
