# Paragraph → Song

A tiny browser app that turns a paragraph into song lyrics and generates a new MP3 with the ElevenLabs music API. Pick a sound and mood, then listen in the page or download your song.

## Example

Here’s the app and a song made from the Zen of Python:

![Paragraph to Song app screenshot](examples/paragraph2song.png)

<audio controls>
  <source src="examples/zen-of-python.mp3" type="audio/mpeg">
  Your browser does not support audio playback.
</audio>

[Download the Zen of Python song (MP3)](examples/zen-of-python.mp3).

## Run it

1. Create an API key with access to ElevenLabs music generation.
2. Set it in your shell and launch the app:

```sh
export ELEVENLABS_API_KEY="your-api-key"
uv run eleven
```

3. Open <http://127.0.0.1:8000>.

The app is served by Django and uses the official ElevenLabs Python SDK to call its `POST /v1/music/stream` endpoint with a `music_v2_5` composition plan. The paragraph is included as the verse lyrics. The API key stays on the server and is never sent to the browser. Set `PORT` to change the local server port. Generated audio is kept in local memory for up to one hour so it can be played or downloaded. Generation requires an active ElevenLabs account with music API access and may use account credits.

## Run tests

```sh
uv run python -m unittest discover -s tests
```