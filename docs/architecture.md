# Architecture

One Python process serves the API and the compiled interface. There is no database: every project is a folder with a `project.json`, so it can be moved, backed up or repaired by hand.

## How a video moves through the app

| Stage | Module | Result kept in the project folder |
|---|---|---|
| Download | `download.py` | `source.*`, `meta.json`, `captions.json` |
| Prepare | `media.py` | `audio.wav`, `poster.jpg`, `preview.mp4` if the browser cannot play the source |
| Listen and watch | `transcribe.py`, `signals.py` | `words.json`, `react.json`, `visual.json` |
| Find | `finder.py`, `llm.py` (optional) | `curve.json`, clips in `project.json` |
| Polish | `transcribe.py`, `llm.py` (optional) | precise subtitles and titles in `project.json` |
| Render | `framing.py`, `captions.py`, `render.py` | `clips/<id>.mp4`, `clips/<id>.srt` |

Every finished stage is reused. After a restart, or when you search again with other settings, only the missing work is done.

## Modules

| Module | Responsibility |
|---|---|
| `server.py` | HTTP API, live events, access control, the interface files |
| `jobs.py` | queues, stages, cancelling, resuming |
| `store.py` | reading, writing and recovering projects |
| `models.py` | the schema: recipe, clip, project |
| `brain.py`, `annotate.py` | the small local models: meaning, speakers, studio voice; emoji and speakers for the words of a clip |
| `channels.py` | channels and playlists: listing, following, taking new videos |
| `deliver.py` | file names; finished clips copied to a folder and announced with a message |
| `soundwave.py` | the sound wave, and a picture for recordings that have none |
| `transcript.py` | everything said in a video: sentences, files to download, search by meaning |
| `marian.py` | the translation models for pairs of languages, converted on this computer |
| `translate.py` | translated subtitles: sentences, the local model or the AI, words placed back over the speech |
| `compose.py`, `look.py`, `effects.py`, `inserts.py` | one frame of the clip: panels, background, color, transitions and their sounds, pictures and videos on top |
| `bumper.py` | your own intro and ending, joined without encoding the clip again |
| `edl.py` | the cuts as a list for other editing programs |
| `fonts.py` | built-in and uploaded fonts, and how wide a text is |
| `presets.py` | built-in and saved recipes |
| `config.py` | paths and global settings |
| `finder.py`, `lexicon.py` | the selection algorithm and its word lists |
| `safe.py` | full disk, low memory, stuck processes, damaged files |
| `report.py`, `check.py` | diagnostics report and installation check |

The interface lives in `web/src` (React and TypeScript) and is compiled into `clipper/static`.

## Rules the code follows

- **Files are written whole or not at all**, through a temporary file (`safe.write_json`).
- **Every error reaches the user as a sentence** that says what to do. Technical details go to the log and the diagnostics report.
- **Every external process is watched** (`safe.Watch`): it stops on request and when it shows no progress.
- **The preview and the render share one plan** (`render.plan`), so what you see is what you get. What can be decided once is decided in Python and sent to the browser: framing, subtitle rows, emoji, times. Where the browser has to repeat a rule (`preview.tsx`, `effects.ts`, `inserts.tsx`), both places say so.
- **AI is optional.** If it fails, the local algorithm carries on.
