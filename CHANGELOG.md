# Changelog

## 1.4.1

- **Clips no longer come out in another language.** YouTube dubs some videos automatically, and each dubbed voice has its own captions; Clipper could take the captions of a dubbed voice (often Arabic, the first in the list) and subtitle the clips in that language. Now it takes only the voice of the original.
- Videos are transcribed as English unless you choose another language or **Detect automatically** in Algorithm, Spoken language. Older saved recipes are changed to English too. If a video clearly sounds like another language, you are told.
- Detecting the language listens to more of the video when the first parts are unclear, and checks YouTube captions against what is actually heard.
- Arabic, Hebrew and other text written from right to left: correct word order, the dots at the right end, one font for all letters and an even box behind the title.

## 1.4.0

**Works on its own**

- Paste a link to a channel, a playlist or a podcast feed and choose the videos to cut. Follow it, and new videos are found, cut and rendered with your recipe.
- Finished clips can be copied to a folder of yours, and a message sent to Discord, Slack, Telegram, ntfy or any webhook.
- Old videos can be deleted automatically after a number of days.

**New**

- The whole transcript of a video: search it by words or by meaning, listen, and make a clip from any sentences. Download it as text or subtitles.
- Podcasts and other sound files: the cover on a background in its colors, a sound wave and subtitles. The sound wave can be added to any clip.
- Find an option: type a few letters, in English or Romanian, and the recipe opens at it.
- Share a clip straight to another app, and send links from other apps to Clipper once it is installed on the phone (both need https).
- Delete several clips at once.

**Better**

- Translations sound natural: a separate model for each pair of languages, with the general one for the rest.
- A library with hundreds of videos starts at once and uses far less memory.

**Fixed**

- Copying the post text works when the app is opened at a plain http address, such as a server on the local network.
- A disk that fills up during a conversion stops it early, with a clear message.

## 1.3.0

**Smarter**

- A multilingual model reads the meaning of the transcript: topics are found in other words, and clips no longer repeat the same idea.
- Speakers are recognised by voice; each can have a subtitle color.
- With two speakers, each half of the frame shows only one of them.
- Slow transitions are recognised, so the framing changes with the picture. Photos shown during a talk appear whole, without their black edges.
- Subtitles, title and post text translated into 25 languages, on your computer or with the AI from Settings. Every line can be corrected.

**More to customise**

- Your own pictures and videos over any part of a clip: whole frame, upper half or card.
- Your own texts at any moment of a clip, with their own font, colors, place and entrance; drag them on the video.
- Framing by moments: one person, both, the whole picture or a place you choose by dragging the picture, for any part of a clip.
- Highlight the words you choose, in any subtitle style.
- Other titles for every clip, taken from what is said in it, one click away.
- Select clips and join them into one video.
- Copy a clip to try another version of it, and take the cuts to DaVinci Resolve, Premiere Pro or Avid as an EDL file.
- Your own intro and ending on every clip.
- Subtitles: new styles and fonts, uploaded fonts, karaoke, glow and underline animations, entrances, emoji, panel, tilt, alignment.
- A closing text, transitions with sound effects, fades, vignette, grain, LUT files, automatic color, gradient and picture backgrounds.
- The same clip in several formats at once, and a cover picture.
- "Use this look for all clips" in the clip editor.
- Studio voice: a neural model that removes noise, echo and hum.

**Fixed**

- On a phone, tapping a word selects only that word.
- Subtitle rows are measured with the real font once: they break in the same place in the preview and in the clip, and no longer jump when a word grows. A word too wide for the frame gets smaller.
- The title, the ending and your own texts break into rows exactly as in the preview.
- An intro or ending joins without encoding at every frame rate (29.97 and 23.976 fps included), and the clip keeps its own rate.
- Text colors are exact on every ffmpeg version.
- Photos taken with a phone are no longer turned on their side.
- On Windows, some files could be served with the wrong type.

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
