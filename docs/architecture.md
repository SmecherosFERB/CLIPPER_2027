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
- **The preview and the render share one plan** (`render.plan`), so what you see is what you get.
- **AI is optional.** If it fails, the local algorithm carries on.
