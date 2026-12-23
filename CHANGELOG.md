# Changelog

## 1.2.0

- English is now the language of the interface, messages, logs, code comments and documentation. Videos in other languages, Romanian included, are transcribed and scored as before.
- File name templates use `{title}`, `{score}`, `{source}` and `{date}`. Recipes saved with the old names keep working.
- The CSV in the archive is now `clips.csv`, with English column names.
- Settings addresses changed from `#/setari/...` to `#/settings/...`.
- Videos can be renamed, and the list on the left can be searched once it has more than six videos.
- Addresses and recipes saved with older versions still open; the `#/setari/...` links lead to the new pages.
- Fixed: an empty title or description showed up as an apostrophe in the CSV.
- Added this changelog and an [architecture guide](docs/architecture.md).

## 1.1.0

- Clip editor with instant preview, text-based cutting, color, sound cleaning, HEVC and AV1 export.
- Work continues after a restart, a crash or a power cut; clear messages for low memory, a full disk and refused downloads.
- Tests on Linux, Windows and macOS, and the Docker image built and started on every change.
