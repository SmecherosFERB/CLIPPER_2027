# Clipper 2027

Paste a YouTube link or drop in a video and get its best moments as vertical clips, with subtitles, a title and a description. It runs on your own computer: no subscription, no watermark, no minute limits.

![Start page: the link, the recipes and the preview](docs/screenshot.webp)

**Contents**

- [Getting started](#getting-started)
- [How clips are chosen](#how-clips-are-chosen)
- [What you can configure](#what-you-can-configure)
- [AI (optional)](#ai-optional)
- [YouTube asks you to sign in](#youtube-asks-you-to-sign-in)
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
| Audience | the most replayed parts on YouTube, when the link has them |

3. Clips with dead stretches in the middle, ads or calls to subscribe lose points.
4. The scores are combined according to the content type and your weights. Then moments are picked that do not overlap or repeat the same topic.
5. The start and the end are placed in a real pause in the sound. When removing pauses, the app also listens to the audio, not just the transcript, so nobody is cut off.

The 0-99 score compares moments within the same video. It is not a guarantee of views. Where nobody speaks (gaming, sports), clips are chosen by energy.

## What you can configure

- **Clips:** automatic or a fixed number, minimum and maximum length, preferred length, minimum score, variety, skipped intro and ending, topics to look for and to avoid, how much each signal counts.
- **Frame:** 9:16, 4:5, 1:1, 16:9; face tracking, two speakers, camera plus game, full picture with background; black bars in the source are cropped automatically.
- **Color:** seven styles, plus brightness, contrast, saturation, temperature and sharpness.
- **Subtitles:** 10 styles, 11 fonts, 5 animations, colors, size, position, spacing, one or two lines, colored key words.
- **Cuts:** pauses and filler words removed, speed, alternating zoom, fade out.
- **Sound:** noise reduction, clearer voice, volume matched to a target (social media, podcast, TV), background music, censoring with your own word list.
- **Brand:** logo, handle, progress bar, `#ad` label.
- **Export:** H.264, HEVC or AV1, quality, file names, SRT subtitles and post text in the archive.

Any combination can be saved as a recipe and moved to another computer as a file. After the analysis you can correct every clip: move its edges, cut video by deleting words, change the text. You see the result immediately, before rendering, including what the buttons in TikTok, Reels and Shorts would cover.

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

Only use videos you have the rights or permission to use.

## Troubleshooting

The app repairs what it can and says plainly what it cannot:

- **Stopped while working** (power cut, update, restart): it continues where it left off. If the same video keeps bringing it down, it stops retrying and tells you.
- **Low memory:** it needs about 1 GB free; 4 GB is recommended. Below that it uses a smaller transcription model and works on one thing at a time. If even that does not fit, you get a message, not a crash.
- **Full disk:** you are warned in advance, and the app still starts so you can delete videos in **Settings, Storage**. A one-hour video needs about 3 GB.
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
