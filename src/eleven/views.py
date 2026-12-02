import uuid

from django.core.cache import cache
from django.http import HttpResponse, HttpResponseNotFound
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from . import GENRES, MOODS, SongGenerationError, generate_song


SONG_CACHE_TIMEOUT = 60 * 60
MAX_FORM_BYTES = 64_000


def _song_cache_key(song_id: uuid.UUID) -> str:
    return f"eleven:song:{song_id}"


def _render_home(
    request, *, lyrics="", genre="pop", mood="happy", error=None, status=200, song_url=None, song_lyrics=""
):
    return render(
        request,
        "eleven/index.html",
        {
            "lyrics": lyrics,
            "genre": genre,
            "mood": mood,
            "genres": GENRES,
            "moods": MOODS,
            "error": error,
            "song_url": song_url,
            "song_lyrics": song_lyrics,
        },
        status=status,
    )


@require_http_methods(["GET", "POST"])
def home(request):
    if request.method == "GET":
        return _render_home(request)

    content_length = request.META.get("CONTENT_LENGTH", "0")
    try:
        request_size = int(content_length)
    except ValueError:
        request_size = 0
    if request_size > MAX_FORM_BYTES:
        return _render_home(
            request,
            error="That request is too large. Try a shorter paragraph.",
            status=400,
        )

    lyrics = request.POST.get("lyrics", "")
    genre = request.POST.get("genre", "")
    mood = request.POST.get("mood", "")
    try:
        audio, content_type = generate_song(lyrics, genre, mood)
    except SongGenerationError as error:
        return _render_home(
            request,
            lyrics=lyrics,
            genre=genre,
            mood=mood,
            error=str(error),
            status=error.status,
        )

    song_id = uuid.uuid4()
    cache.set(_song_cache_key(song_id), (audio, content_type, lyrics.strip()), timeout=SONG_CACHE_TIMEOUT)
    return redirect("song_result", song_id=song_id)


@require_GET
def song_result(request, song_id):
    result = cache.get(_song_cache_key(song_id))
    if result is None:
        return HttpResponseNotFound("This song has expired. Make another one!")

    _, _, lyrics = result
    return _render_home(
        request,
        song_url=reverse("song_audio", kwargs={"song_id": song_id}),
        song_lyrics=lyrics,
    )


@require_GET
def song_audio(request, song_id):
    result = cache.get(_song_cache_key(song_id))
    if result is None:
        return HttpResponseNotFound("This song has expired. Make another one!")

    audio, content_type, _ = result
    response = HttpResponse(audio, content_type=content_type)
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    response["Content-Disposition"] = f'{disposition}; filename="your-paragraph-song.mp3"'
    return response