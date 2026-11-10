# Spotify AI RJ

A personal radio station on top of Spotify. While your playlist plays, an AI radio jockey talks between songs
and over song endings, like a real late-night host. It introduces songs, jokes about life, drops music trivia,
plays station jingles and reads the news. Claude writes every line live, and a local text-to-speech model
(Kokoro) voices it.

It runs on a **Windows PC** (Python) and as an **Android app** (Kotlin) on the phone. The music always plays in
your normal Spotify app; the RJ controls it through the Spotify Web API and plays its voice alongside.

A personal hobby and learning project about AI voice. Everything that happened, with the reasoning and
measurements, is in [PROJECT_LOG.md](PROJECT_LOG.md). How it all works (architecture, code flow,
design decisions, with diagrams) is in [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## The hosts

| Host | Station | Music | Voice (Kokoro) | Personality |
|---|---|---|---|---|
| **RJ Mike** | Midnight Amp 98.8 FM | Classic rock, 70s–90s | `am_michael`, 1.18× | A mellow, soulful late-night rock sage: wisdom with a dry twist, open-road romance |
| **Roxy** | Neon 101.5 FM | Pop, 2000s to today | `bf_isabella`, +4% pitch | A bubbly, bossy, chaotic British party girl who satirises modern life |
| **Big Smoke** | Lowrider 104.7 FM | West Coast hip hop, old school to now | `am_adam`, −10% pitch, 1.12× | A laid-back West Coast head: music-nerd trivia, crew talk, lowrider culture |

Each host has their own idents, taglines and drop-in topics. Mike and Roxy also have station jingles and a news
bulletin (Backstage Bulletin and Neon News). All three personalities are original, inspired by the feel of
GTA radio hosts.

## What the RJ does

- **Format clock:** in every 10 songs, the endings are 2 straight handovers, 2 station IDs, 3 talk breaks and
  3 drop-ins, in shuffled order.
- **Talk breaks that "hit the post":** the RJ talks over the end of a song and the next song's intro, timed from
  timed lyrics (LRCLIB) so the last word lands as the vocals start.
- **Drop-ins:** a short line over a chorus or chant. Claude picks the moment from the timed lyrics (anywhere in
  the song on the PC, near the end on the phone), and the music dips under the voice.
- **Station IDs:** spoken idents, plus synthesized jingles (`jingle.py`) on every other ID.
- **News bulletins (1 in 10 songs):** real music and celebrity news from RSS feeds, plus one web-searched story
  about the next song's artist, plus the weather. Written in the host's own words and wrapped in news jingles.
- **Program director (optional):** Claude chooses which song gets which moment, looking at the lyrics, the
  intros and the next 4 songs, while the format clock still sets the mix. On the PC it writes a brief for each
  break: how long (a one-liner up to 25s), what it's about (an "angle": a fact, a joke, a callback, a tease),
  where a talk break comes in (over the end, over the outro, or a cold link after the song), and now and then a
  second moment in the same song. Code keeps the guardrails (no impossible timings, one long break in 8, a longer
  break after 3 quick ones).
- **One song ahead (PC):** the next song's lines are written and voiced while this one plays, so they're ready
  when it starts.
- **Small touches:** time checks rounded the way radio says them ("coming up to half past nine"), pet names and
  swearing rationed in code, a 10-line memory so jokes don't repeat, loudness-aware music dips (phone), and a
  Skip button.

## How it works

```
 Spotify app (PC or phone) ◀── play / pause / next / volume ── RJ show loop (phase4.py / OnAir.kt)
        │ now playing + queue                                        │
        └──────────────────────────────▶ format clock / director ────┤ what this song's ending gets
                                                                     │
   LRCLIB timed lyrics ─────────────────────────────────────────────▶│ where the vocals start, which hooks
   RSS feeds, web search, Open-Meteo ───────────────────────────────▶│ news and weather
                                                                     ▼
                                                  Claude (Sonnet 5.5): the line, in the host's persona
                                                                     ▼
                                                  Kokoro TTS (local): the voice, with the host's pitch and speed
                                                                     ▼
                                          played over / between the songs, Spotify dipped underneath
```

Lines are prepared ahead of their moment: on the PC a whole song ahead, and on the phone 2 minutes ahead (a full
song ahead for news), because the phone voices at about 0.42× real time.

## Running it on the PC

1. **Install:** Python 3.11+, then:
   ```
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
2. **Voice model:** download `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the
   [kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases) into `models/`.
3. **Settings:** copy `.env.example` to `.env` and fill in your Spotify Client ID and Anthropic API key.
   Spotify needs Premium and a developer app with the redirect `http://127.0.0.1:8888/callback`.
4. **Run:** play something in Spotify on any device, then:
   ```
   .venv\Scripts\python phase4.py                  # RJ Mike
   .venv\Scripts\python phase4.py --host pop       # Roxy
   .venv\Scripts\python phase4.py --host hiphop    # Big Smoke
   ```
   Options: `--director` (program director, or `RJ_DIRECTOR=1` in `.env`), `--no-news`, `--jump` (test mode:
   skips ahead to each moment). For example, Roxy with the director in test mode:
   `.venv\Scripts\python phase4.py --director --jump --host pop`.
   Press **S** to skip whatever the RJ is saying. Everything the show prints is also saved to
   `logs/show-<date>.log`. The weather in news bulletins is for `RJ_WEATHER_CITY` (default Beverly Hills).

**Tools:**

| Script | What it does |
|---|---|
| `voice_audition.py --set <name>` | Render one line in many candidate voices |
| `preview_persona.py --host <host>` | Write and voice six links for a host |
| `jingle.py [--host pop] [--news] [--use]` | Synthesize station or news jingles (`--use` puts the picked ones on air) |
| `plan_dropins.py` / `simulate_director.py [--lines]` / `simulate_news.py` | Dry runs of drop-ins, the director (with `--lines`, the line each brief produces), and news |
| `tts_lightweight.py` | Compare fp32 / fp16 / int8 Kokoro |
| `make_test_playlist.py` | Build the drop-in test playlist |

## Running it on the phone

The Android app lives in `android/`. It's a personal build: the API key is compiled in, so don't share the APK.

1. **Build** (with `.env` filled in; the build reads it):
   ```
   cd android
   set JAVA_HOME=<Android Studio>\jbr
   gradlew assembleDebug
   adb install -r app\build\outputs\apk\debug\app-debug.apk
   ```
   On MIUI, accept the "Install via USB" prompt on the phone.
2. **Voice model:** download `kokoro-multi-lang-v1_0` from the
   [sherpa-onnx TTS models](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models). Push
   `model.onnx`, `voices.bin`, `tokens.txt`, `lexicon-us-en.txt` and `espeak-ng-data/` to
   `/sdcard/Android/data/com.example.spotifyrj/files/kokoro/`. From Git Bash, prefix `adb` with
   `MSYS_NO_PATHCONV=1`. Uninstalling the app deletes this folder.
3. **Use it:** in the app, log in to Spotify. In **Settings**, pick the host, program director, news and weather
   city, and voice speed and volume, then tap **Save**. Tap **Start RJ**. The notification has **Skip** and
   **Stop**.

## Project layout

```
rj/                   PC engine: hosts, prompts (all prompt text), writer (Claude), voice (Kokoro),
                      lyrics, format clock, director, news, Spotify client
phase4.py             the PC show (phase1–3 are the earlier steps, still runnable)
android/app/src/...   the phone app: OnAir.kt (show loop), RJWriter/Prompts/Hosts (mirror of rj/),
                      RJVoice (sherpa-onnx Kokoro), News, Director, Settings
audio/jingles/        on-air station jingles (shared with the phone as app assets)
audio/news/           news bulletin intros, separators and outros
PROJECT_LOG.md        the full story: decisions, experiments, measurements, learning notes
```

Not in git: `.env` (secrets), `models/`, `cache/` (lyrics), `samples/` (listening tests) and `logs/`.
