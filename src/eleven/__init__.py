import json
import math
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


API_URL = "https://api.elevenlabs.io/v1/music/stream?output_format=mp3_44100_128"
MAX_LYRICS_LENGTH = 2000
GENRES = {
    "pop": "catchy pop",
    "indie": "warm indie folk",
    "rock": "energetic rock",
    "jazz": "smooth jazz",
    "synthwave": "dreamy synthwave",
    "lo-fi": "laid-back lo-fi",
    "country": "acoustic country",
    "disco": "playful disco",
}
MOODS = {
    "happy": "joyful and upbeat",
    "chill": "relaxed and mellow",
    "dramatic": "cinematic and dramatic",
    "silly": "quirky and silly",
}


class SongGenerationError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def build_composition_plan(lyrics: str, genre: str, mood: str) -> dict:
    if not isinstance(lyrics, str):
        raise SongGenerationError("Enter your paragraph as text.")
    lyrics = lyrics.strip()
    if not lyrics:
        raise SongGenerationError("Add a paragraph first so there are lyrics to sing.")
    if len(lyrics) > MAX_LYRICS_LENGTH:
        raise SongGenerationError(f"Keep your paragraph under {MAX_LYRICS_LENGTH} characters.")
    if not isinstance(genre, str) or genre not in GENRES:
        raise SongGenerationError("Choose one of the available music styles.")
    if not isinstance(mood, str) or mood not in MOODS:
        raise SongGenerationError("Choose one of the available moods.")

    duration_ms = min(120_000, max(15_000, math.ceil(len(lyrics.split()) / 2.5 * 1000 + 10_000)))
    chunk = {
        "text": f"[Verse 1]\n{lyrics}",
        "duration_ms": duration_ms,
        "positive_styles": [GENRES[genre], MOODS[mood], "clear lead vocals"],
    }
    return {"composition_plan": {"chunks": [chunk]}, "model_id": "music_v2_5"}


def generate_song(lyrics: str, genre: str, mood: str, api_key: str | None = None) -> tuple[bytes, str]:
    payload = build_composition_plan(lyrics, genre, mood)
    api_key = api_key or os.environ.get("ELEVENLABS_API_KEY")
    if not api_key:
        raise SongGenerationError(
            "ElevenLabs API key is not configured. Set ELEVENLABS_API_KEY and restart the app.",
            status=503,
        )

    request = Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=300) as response:
            audio = response.read()
            content_type = response.headers.get("Content-Type", "audio/mpeg").split(";", 1)[0]
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        try:
            response_body = json.loads(details)
            details = response_body.get("detail", response_body.get("message", details))
            if isinstance(details, dict):
                details = details.get("message", str(details))
        except (json.JSONDecodeError, AttributeError):
            pass
        raise SongGenerationError(f"ElevenLabs could not make this song: {details}", status=502) from error
    except URLError as error:
        raise SongGenerationError(f"Could not connect to ElevenLabs: {error.reason}", status=502) from error

    if not audio:
        raise SongGenerationError("ElevenLabs returned an empty audio file. Try again.", status=502)
    if not content_type.startswith("audio/"):
        raise SongGenerationError("ElevenLabs returned an unexpected response instead of audio.", status=502)
    return audio, content_type


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "eleven.settings")
    from django.core.management import execute_from_command_line

    port = os.environ.get("PORT", "8000")
    execute_from_command_line(["eleven", "runserver", f"127.0.0.1:{port}"])
