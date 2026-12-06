import json
import os
import unittest
import uuid
from unittest.mock import patch

import django
import httpx
from elevenlabs.client import ElevenLabs
from elevenlabs.core.api_error import ApiError

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "eleven.settings")
django.setup()

from django.core.cache import cache
from django.test import Client, RequestFactory
from django.urls import reverse

from eleven import SongGenerationError, build_composition_plan, generate_song, main
from eleven.views import MAX_FORM_BYTES, home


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
        with patch.dict(os.environ, {}, clear=True), patch("eleven.ElevenLabs") as mocked_client:
            with self.assertRaisesRegex(SongGenerationError, "ELEVENLABS_API_KEY") as error:
                generate_song("A small song.", "pop", "happy")

        self.assertEqual(error.exception.status, 503)
        mocked_client.assert_not_called()

    def test_posts_composition_plan_and_returns_audio(self):
        with patch("eleven.ElevenLabs") as mocked_client:
            mocked_client.return_value.music.stream.return_value = iter((b"fake mp3 ", b"data"))
            audio, content_type = generate_song("A small song.", "disco", "silly", api_key="test-key")

        mocked_client.assert_called_once_with(api_key="test-key")
        request = mocked_client.return_value.music.stream.call_args.kwargs
        self.assertEqual(request["composition_plan"]["chunks"][0]["text"], "[Verse 1]\nA small song.")
        self.assertEqual(request["model_id"], "music_v2_5")
        self.assertEqual(request["output_format"], "mp3_44100_128")
        self.assertEqual(request["request_options"], {"timeout_in_seconds": 300})
        self.assertEqual(audio, b"fake mp3 data")
        self.assertEqual(content_type, "audio/mpeg")

    def test_sdk_sends_plan_to_music_stream_endpoint(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, content=b"fake mp3 data", headers={"content-type": "audio/mpeg"})

        with httpx.Client(transport=httpx.MockTransport(respond)) as http_client:
            sdk_client = ElevenLabs(api_key="test-key", httpx_client=http_client)
            with patch("eleven.ElevenLabs", return_value=sdk_client):
                audio, content_type = generate_song("A small song.", "pop", "happy", api_key="test-key")

        request = requests[0]
        self.assertEqual(request.url.path, "/v1/music/stream")
        self.assertEqual(request.url.params["output_format"], "mp3_44100_128")
        self.assertEqual(request.headers["xi-api-key"], "test-key")
        self.assertEqual(json.loads(request.content)["composition_plan"]["chunks"][0]["text"], "[Verse 1]\nA small song.")
        self.assertEqual(audio, b"fake mp3 data")
        self.assertEqual(content_type, "audio/mpeg")

    def test_translates_provider_http_errors(self):
        error_bodies = (
            ({"detail": "quota reached"}, "quota reached"),
            ({"message": "provider failure"}, "provider failure"),
            ({"detail": {"message": "nested failure"}}, "nested failure"),
            ([], r"\[\]"),
            ("not json", "not json"),
        )

        for body, expected_message in error_bodies:
            with self.subTest(body=body):
                error = ApiError(headers={}, status_code=429, body=body)
                with patch("eleven.ElevenLabs") as mocked_client:
                    mocked_client.return_value.music.stream.side_effect = error
                    with self.assertRaisesRegex(SongGenerationError, expected_message) as raised:
                        generate_song("A small song.", "pop", "happy", api_key="test-key")

                self.assertEqual(raised.exception.status, 502)

    def test_translates_connection_errors(self):
        with patch("eleven.ElevenLabs") as mocked_client:
            mocked_client.return_value.music.stream.side_effect = httpx.ConnectError("network is unavailable")
            with self.assertRaisesRegex(SongGenerationError, "Could not connect.*network is unavailable") as raised:
                generate_song("A small song.", "pop", "happy", api_key="test-key")

        self.assertEqual(raised.exception.status, 502)

    def test_rejects_empty_provider_response(self):
        with patch("eleven.ElevenLabs") as mocked_client:
            mocked_client.return_value.music.stream.return_value = iter(())
            with self.assertRaisesRegex(SongGenerationError, "empty audio file") as raised:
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