from django.urls import path

from . import views


urlpatterns = [
    path("", views.home, name="home"),
    path("songs/<uuid:song_id>/", views.song_result, name="song_result"),
    path("songs/<uuid:song_id>/audio/", views.song_audio, name="song_audio"),
]