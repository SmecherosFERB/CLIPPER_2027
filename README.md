# Clipper 2027

Paste a YouTube link or drop in a video or a podcast and get its best moments as vertical clips, with subtitles, a title and a description. It runs on your own computer: no subscription, no watermark, no minute limits.

![Start page: the link, the recipes and the preview](docs/screenshot.webp)

**Contents**

- [Getting started](#getting-started)
- [How clips are chosen](#how-clips-are-chosen)
- [What you can configure](#what-you-can-configure)
- [AI (optional)](#ai-optional)
- [YouTube asks you to sign in](#youtube-asks-you-to-sign-in)
- [Channels and playlists](#channels-and-playlists)
- [Troubleshooting](#troubleshooting)
- [Network access](#network-access)
- [Development](#development)

## Getting started

You need **Python 3.12 - 3.14** and **ffmpeg** (7 or newer if possible). On a Mac use `brew install ffmpeg-full`, because the plain Homebrew build can no longer draw subtitles. The Docker image includes both: ffmpeg 9.1 on a stable Debian base with Python 3.13.

**macOS and Linux**

```bash
./start.sh
```

**Windows**: double-click `start.bat`.

**Docker**

```bash
docker compose up --build
```

The app opens at <http://localhost:8027>. The first start installs the dependencies, and the first video downloads the transcription models (almost 2 GB for languages other than English). To fetch them ahead of time:

```bash
./start.sh --fetch-models
```

## How clips are chosen

1. The speech is transcribed and split into complete sentences, so a clip does not start or end in the middle of an idea.
2. Every passage gets five scores:

| Signal | What it measures |
|---|---|
| Hook | how strongly the first seconds grab attention: questions, numbers, strong claims |
| Coherence | whether it starts and ends cleanly and keeps its pace |
| Value | concrete information, emotion, words that are rare in the rest of the video |
| Energy | voice, laughter, applause, movement |
| Audience | the most replayed parts on YouTube; on Twitch, the clips made by viewers and the reactions in the chat |

3. Clips with dead stretches in the middle, ads or calls to subscribe lose points.
4. The scores are combined according to the content type and your weights. Then moments are picked that do not overlap or repeat the same topic.
5. A small multilingual model compares passages by meaning, so your topics are found even when other words are used, and two clips do not tell the same thing.
6. The start and the end are placed in a real pause in the sound. When removing pauses, the app also listens to the audio, not just the transcript, so nobody is cut off.

**Streams.** Twitch streams over 75 minutes come as a small copy, and the chosen moments are then downloaded in full quality (**Settings** has a switch for the whole stream in full quality). The streamer's camera is placed at the top and the screen below it. For streams from a file, choose **Live stream** as the content type.

Sound files work too. A podcast without a picture gets its cover on a background in the same colors, with a sound wave and subtitles.

The 0-99 score compares moments within the same video. It is not a guarantee of views. Where nobody speaks (gaming, sports), clips are chosen by energy.

## What you can configure

- **Clips:** automatic or a fixed number, minimum and maximum length, preferred length, minimum score, variety, skipped intro and ending, topics to look for and to avoid, how much each signal counts.
- **Frame:** 9:16, 4:5, 1:1, 16:9; face tracking, two speakers, camera plus game, full picture or a rounded card on a blurred, colored, gradient or picture background; black bars in the source are cropped automatically.
- **Color:** 11 styles and automatic correction, brightness, contrast, saturation, temperature, sharpness, vignette, film grain and your own LUT (`.cube`).
- **Spoken language:** English unless you choose another one or **Detect automatically** (in Algorithm). On videos dubbed by YouTube, only the original voice is used.
- **Subtitles:** 17 styles, 16 fonts plus your own, 8 animations and 5 entrances, a different color for every speaker, emoji that match the words, translation into 25 languages, colors, size, position, tilt, spacing, a panel behind the text.
- **Title and ending:** a title at the start and a closing text ("Follow for more"), each with its own style, font and entrance.
- **Cuts and transitions:** pauses and filler words removed, speed, alternating or slow zoom; flash, zoom, shake, blur or dip where a new idea starts; fade in and out.
- **Sound:** studio voice (removes noise, echo and hum), clearer voice, volume matched to a target (social media, podcast, TV), background music that steps back when someone speaks, sound effects at transitions, censoring with your own word list.
- **Brand:** logo, handle, a sound wave that moves with the voice, progress bar, `#ad` label, your own intro and ending on every clip.
- **Export:** H.264, HEVC or AV1, quality, the same clip in several formats at once, a cover picture, file names, SRT subtitles and post text in the archive.

Any combination can be saved as a recipe and moved to another computer as a file. After the analysis you can correct every clip: move its edges, cut video by deleting words, change the text, pick the emoji and the speaker, correct the translation, and cover any part with your own pictures and videos, add your own texts at any moment, and choose who is seen in each part (one person, both, the whole picture or a place of your choice). The whole transcript is there to search, by words or by meaning; choose any sentences and they become a new clip. Copy a clip to try a second version, join several into one video, or take its cut list (EDL) to DaVinci Resolve, Premiere Pro or Avid. The look of one clip can be applied to all of them. You see the result immediately, before rendering, including what the buttons in TikTok, Reels and Shorts would cover.

### What runs on your computer

All of these are free and open source, are downloaded once and never send anything out:

| Model | Used for | Size |
|---|---|---|
| Whisper (faster-whisper) | transcription | up to 2 GB |
| MiniLM | meaning: topics, repeated ideas, emoji | 135 MB |
| CAM++ | who is speaking | 29 MB |
| DeepFilterNet 3 | studio voice | 9 MB |
| Opus-MT (Helsinki-NLP, CC-BY 4.0) | translated subtitles, for 16 languages and into English; only if you choose a language | 0.5 to 0.9 GB to download, 0.25 GB kept |
| M2M100 | translated subtitles, for the other languages | 1.3 GB, or 0.5 GB with little memory |
| YAMNet | laughter, applause, music | 16 MB |
| YuNet | finding faces | included |

If one of them cannot be downloaded, the rest of the app works without it. **Settings, AI** shows which ones are ready.

## AI (optional)

Everything works without AI, using the local algorithm. With AI, a model reads the transcript, chooses by meaning and writes better titles. Turn it on in **Settings**:

- **Claude**, with a key entered in Settings or with the sign-in on your computer:

  ```bash
  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
  ```

- **Any OpenAI-compatible server**, including local ones (Ollama, LM Studio).

Only text is sent (the transcript and the video title), never the picture or the sound.

## YouTube asks you to sign in

Sometimes YouTube wants confirmation that you are not a robot. In **Settings**, choose the browser you are signed in to YouTube with or upload a `cookies.txt` file. Otherwise, download the video yourself and drop it into the app.

Every day, in the background, the app fetches the latest yt-dlp, because YouTube changes often. It checks the new version before using it.

## Channels and playlists

Paste a link to a channel, a playlist or a podcast feed (RSS) and choose the videos to cut from the list. For Twitch channels you can also pick from the most watched clips of the day, week or month; for YouTube channels, from past streams and Shorts. Turn on **Follow** and Clipper looks for new videos on its own, as often as you choose, and cuts them with your recipe. You decide how many to take each time, how long they must be and which words the title must contain. A stream that is still live is taken after it ends. Followed channels are in **Settings, Channels**; in **Settings, Storage** you can have old videos deleted automatically.

In **Settings, Delivery** choose a folder where finished clips are copied and an address where Clipper sends a message when they are ready (Discord, Slack, Telegram, ntfy or any webhook). In Docker, first add the folder under `volumes` in `docker-compose.yml`; the line is already there, commented out.

Only use videos you have the rights or permission to use.

## Troubleshooting

The app repairs what it can and says plainly what it cannot:

- **Stopped while working** (power cut, update, restart): it continues where it left off. If the same video keeps bringing it down, it stops retrying and tells you.
- **Low memory:** it needs about 1 GB free; 4 GB is recommended. Below that it uses a smaller transcription model and works on one thing at a time. If even that does not fit, you get a message, not a crash.
- **Full disk:** you are warned in advance, and the app still starts so you can delete videos in **Settings, Storage**. A one-hour video needs about 3 GB; a four-hour Twitch stream about 2 GB, because only the chosen moments come in full quality.
- **Damaged files:** damaged projects, models and settings are recovered or downloaded again.

For anything else, **Settings, Diagnostics** shows a report you can copy, without passwords or keys. To check the whole installation:

```bash
./start.sh --check
```

In Docker:

```bash
docker compose exec clipper python -m clipper --check
```

## Network access

By default the app only answers on your own computer. To use it from a phone or another computer, set a password:

```bash
CLIPPER_PASSWORD=your-password ./start.sh --host 0.0.0.0
```

| Variable | Purpose |
|---|---|
| `CLIPPER_DATA` | where projects are kept (default `./data`) |
| `CLIPPER_MODELS` | where the models are kept |
| `CLIPPER_PASSWORD` | the access password |

On a phone, add Clipper to the home screen. Sharing clips to other apps, receiving links from them and notifications need https, so put a reverse proxy with a certificate in front; everything else works without it.

## Development

```bash
.venv/bin/pip install -e ".[dev]" && .venv/bin/ruff check && .venv/bin/python -m pytest
```

```bash
cd web && npm install && npm run build
```

The compiled interface is included in `clipper/static`, so Node is only needed if you change `web/`. Exact versions are pinned in `requirements.lock`, so the installation is the same everywhere. To update them:

```bash
uv pip compile pyproject.toml --universal --python-version 3.12 --upgrade --generate-hashes -o requirements.lock
```

- [Architecture](docs/architecture.md): how the code is organised and how a video moves through it
- [Changelog](CHANGELOG.md)
- [Market analysis](docs/market-analysis.md)
- [Licenses of bundled components](clipper/assets/LICENSES.md)
