import json
import os
import unittest
import uuid
from io import BytesIO
from urllib.error import HTTPError, URLError
from unittest.mock import patch

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "eleven.settings")
django.setup()

from django.core.cache import cache
from django.test import Client, RequestFactory
from django.urls import reverse

from eleven import SongGenerationError, build_composition_plan, generate_song, main
from eleven.views import MAX_FORM_BYTES, home


class FakeResponse:
    def __init__(self, audio=b"fake mp3 data", content_type="audio/mpeg; charset=binary"):
        self.audio = audio
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def read(self):
        return self.audio


class SongPlanTests(unittest.TestCase):
    def test_plan_uses_input_as_verse_lyrics(self):
        lyrics = "Rain on the window.\nThe cat conducts the night."

        plan = build_composition_plan(lyrics, "indie", "chill")

        self.assertEqual(plan["model_id"], "music_v2_5")
        chunk = plan["composition_plan"]["chunks"][0]
        self.assertEqual(chunk["text"], f"[Verse 1]\n{lyrics}")
        self.assertEqual(chunk["positive_styles"], ["warm indie folk", "relaxed and mellow", "clear lead vocals"])
        self.assertGreaterEqual(chunk["duration_ms"], 15_000)
        self.assertLessEqual(chunk["duration_ms"], 120_000)

    def test_rejects_empty_or_overlong_lyrics(self):
        with self.assertRaisesRegex(SongGenerationError, "Add a paragraph"):
            build_composition_plan("  ", "pop", "happy")
        with self.assertRaisesRegex(SongGenerationError, "under 2000 characters"):
            build_composition_plan("a" * 2001, "pop", "happy")
        with self.assertRaisesRegex(SongGenerationError, "as text"):
            build_composition_plan(None, "pop", "happy")

    def test_rejects_unknown_style(self):
        with self.assertRaisesRegex(SongGenerationError, "available music styles"):
            build_composition_plan("A small song.", "unknown", "happy")
        with self.assertRaisesRegex(SongGenerationError, "available music styles"):
            build_composition_plan("A small song.", ["pop"], "happy")
        with self.assertRaisesRegex(SongGenerationError, "available moods"):
            build_composition_plan("A small song.", "pop", None)

    def test_requires_api_key(self):
        with patch.dict(os.environ, {}, clear=True), patch("eleven.urlopen") as mocked_urlopen:
            with self.assertRaisesRegex(SongGenerationError, "ELEVENLABS_API_KEY") as error:
                generate_song("A small song.", "pop", "happy")

        self.assertEqual(error.exception.status, 503)
        mocked_urlopen.assert_not_called()

    def test_posts_composition_plan_and_returns_audio(self):
        with patch("eleven.urlopen", return_value=FakeResponse()) as mocked_urlopen:
            audio, content_type = generate_song("A small song.", "disco", "silly", api_key="test-key")

        request = mocked_urlopen.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(request.get_header("Xi-api-key"), "test-key")
        self.assertIn("/v1/music/stream", request.full_url)
        self.assertEqual(body["model_id"], "music_v2_5")
        self.assertEqual(body["composition_plan"]["chunks"][0]["text"], "[Verse 1]\nA small song.")
        self.assertEqual(audio, b"fake mp3 data")
        self.assertEqual(content_type, "audio/mpeg")

    def test_translates_provider_http_errors(self):
        error_bodies = (
            (b'{"detail":"quota reached"}', "quota reached"),
            (b'{"message":"provider failure"}', "provider failure"),
            (b'{"detail":{"message":"nested failure"}}', "nested failure"),
            (b'[]', r"\[\]"),
            (b"not json", "not json"),
        )

        for body, expected_message in error_bodies:
            with self.subTest(body=body):
                error = HTTPError("https://example.test", 429, "Too Many Requests", {}, BytesIO(body))
                try:
                    with patch("eleven.urlopen", side_effect=error):
                        with self.assertRaisesRegex(SongGenerationError, expected_message) as raised:
                            generate_song("A small song.", "pop", "happy", api_key="test-key")
                finally:
                    error.close()

                self.assertEqual(raised.exception.status, 502)

    def test_translates_connection_errors(self):
        with patch("eleven.urlopen", side_effect=URLError("network is unavailable")):
            with self.assertRaisesRegex(SongGenerationError, "Could not connect.*network is unavailable") as raised:
                generate_song("A small song.", "pop", "happy", api_key="test-key")

        self.assertEqual(raised.exception.status, 502)

    def test_rejects_empty_or_non_audio_provider_responses(self):
        for response, message in (
            (FakeResponse(audio=b""), "empty audio file"),
            (FakeResponse(content_type="application/json"), "unexpected response"),
        ):
            with self.subTest(message=message), patch("eleven.urlopen", return_value=response):
                with self.assertRaisesRegex(SongGenerationError, message) as raised:
                    generate_song("A small song.", "pop", "happy", api_key="test-key")

            self.assertEqual(raised.exception.status, 502)

    def test_main_uses_configured_port(self):
        with patch.dict(os.environ, {"PORT": "8123"}), patch(
            "django.core.management.execute_from_command_line"
        ) as execute:
            main()

        execute.assert_called_once_with(["eleven", "runserver", "127.0.0.1:8123"])


class DjangoViewTests(unittest.TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()

    def test_home_renders_server_side_form_without_javascript(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('method="post"', html)
        self.assertIn("csrfmiddlewaretoken", html)
        self.assertNotIn("app.js", html)

    def test_invalid_form_shows_validation_error(self):
        response = self.client.post("/", {"lyrics": "  ", "genre": "pop", "mood": "happy"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("Add a paragraph first", response.content.decode())

    def test_generated_song_is_available_for_playback_and_download(self):
        with patch("eleven.views.generate_song", return_value=(b"fake mp3 data", "audio/mpeg")):
            response = self.client.post(
                "/", {"lyrics": "A small song.", "genre": "disco", "mood": "silly"}
            )

        self.assertEqual(response.status_code, 302)
        result_page = self.client.get(response["Location"])
        self.assertEqual(result_page.status_code, 200)
        html = result_page.content.decode()
        self.assertIn("Your words have a melody!", html)
        self.assertIn("<audio controls", html)
        self.assertIn('<p class="song-lyrics">A small song.</p>', html)

        audio_url = f'{response["Location"]}audio/'
        audio_response = self.client.get(audio_url)
        self.assertEqual(audio_response.content, b"fake mp3 data")
        self.assertEqual(audio_response["Content-Type"], "audio/mpeg")

        download_response = self.client.get(f"{audio_url}?download=1")
        self.assertIn("attachment", download_response["Content-Disposition"])

    def test_missing_api_key_error_is_rendered_with_service_unavailable_status(self):
        error = SongGenerationError("ElevenLabs API key is not configured.", status=503)
        with patch("eleven.views.generate_song", side_effect=error):
            response = self.client.post(
                "/", {"lyrics": "A small song.", "genre": "pop", "mood": "happy"}
            )

        self.assertEqual(response.status_code, 503)
        self.assertIn("API key is not configured", response.content.decode())

    def test_oversized_form_is_rejected_without_generating_song(self):
        request = RequestFactory().post("/", {"lyrics": "A small song.", "genre": "pop", "mood": "happy"})
        request.META["CONTENT_LENGTH"] = str(MAX_FORM_BYTES + 1)

        with patch("eleven.views.generate_song") as generate:
            response = home(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("request is too large", response.content.decode())
        generate.assert_not_called()

    def test_non_numeric_content_length_does_not_block_song_generation(self):
        request = RequestFactory().post("/", {"lyrics": "A small song.", "genre": "pop", "mood": "happy"})
        request.META["CONTENT_LENGTH"] = "not-a-number"

        with patch("eleven.views.generate_song", return_value=(b"fake mp3 data", "audio/mpeg")):
            response = home(request)

        self.assertEqual(response.status_code, 302)

    def test_expired_song_pages_and_audio_return_not_found(self):
        song_id = uuid.uuid4()

        result_response = self.client.get(reverse("song_result", kwargs={"song_id": song_id}))
        audio_response = self.client.get(reverse("song_audio", kwargs={"song_id": song_id}))

        self.assertEqual(result_response.status_code, 404)
        self.assertIn("song has expired", result_response.content.decode())
        self.assertEqual(audio_response.status_code, 404)
        self.assertIn("song has expired", audio_response.content.decode())


if __name__ == "__main__":
    unittest.main()