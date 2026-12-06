import json
import math
import os

import httpx
from elevenlabs.client import ElevenLabs
from elevenlabs.core.api_error import ApiError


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


def _provider_error_message(body) -> str:
    if isinstance(body, bytes):
        body = body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except json.JSONDecodeError:
            return body

    details = body
    if isinstance(body, dict):
        details = body.get("detail", body.get("message", body))
        if isinstance(details, dict):
            details = details.get("message", str(details))
    return str(details)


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

    client = ElevenLabs(api_key=api_key)
    try:
        audio = b"".join(
            client.music.stream(
                composition_plan=payload["composition_plan"],
                model_id=payload["model_id"],
                output_format="mp3_44100_128",
                request_options={"timeout_in_seconds": 300},
            )
        )
    except ApiError as error:
        details = _provider_error_message(error.body)
        raise SongGenerationError(f"ElevenLabs could not make this song: {details}", status=502) from error
    except httpx.RequestError as error:
        raise SongGenerationError(f"Could not connect to ElevenLabs: {error}", status=502) from error

    if not audio:
        raise SongGenerationError("ElevenLabs returned an empty audio file. Try again.", status=502)
    return audio, "audio/mpeg"


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "eleven.settings")
    from django.core.management import execute_from_command_line

    port = os.environ.get("PORT", "8000")
    execute_from_command_line(["eleven", "runserver", f"127.0.0.1:{port}"])
