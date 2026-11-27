# Spotify AI RJ — Project Log

A personal app that plays music from Spotify and, between songs and over song endings, has an AI radio jockey
(RJ) talk: witty links, music trivia, station IDs and jingles, and news bulletins, the way a real radio host
does. Built for fun and to learn how AI voice applications work. The quick overview and setup are in
[README.md](README.md). This log is the full story.

**Goals**
1. Make listening more fun with RJ-style radio between and over songs.
2. Learn how AI voice applications work: LLMs for the script, text-to-speech, voice design, timing and latency,
   and running models on a phone.

**Where it stands (Nov 13, 2026):** three hosts on three stations, on the PC and on an Android phone, both running the
same show. The program director decides each break's length (one-liner to 25 s), its angle, where a talk break
comes in (over the end, over the outro, or a cold link), drop-ins anywhere in the song and now and then two moments
in one song; everything is prepared one song ahead. The RJ talks to the listener rather than about the lyrics, the
music dips only lightly when nobody is singing, news includes world stories, and instrumental (trance/electronic)
tracks get talk over the beat.
The hosts:
- **RJ Mike** on Midnight Amp 98.8 (classic rock),
- **Roxy** on Neon 101.5 (pop),
- **Big Smoke** on Lowrider 104.7 (West Coast hip hop).

The show has a format clock, talk breaks that hit the post, drop-ins over hooks, station IDs with synthesized
jingles, news bulletins with weather, and an optional LLM program director.

---

## 1. How it works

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

At each song change the show decides what the song's **ending** gets:

| Moment | What happens | How it's timed |
|---|---|---|
| Straight | nothing; the next song follows | — |
| Station ID | a spoken ident, or a jingle on every other ID | idents start 3.5s before the end; jingles play between the songs (song A pauses, song B comes in under the jingle's ring-out) |
| Talk break | the RJ introduces the next song | starts so the last word lands as the next song's vocals begin ("hitting the post"), from timed lyrics; a normal link if the next song sings straight away |
| Drop-in | a short line over a chorus or chant near the end | Claude picks the moment from the timed lyrics; the music dips under the voice (loudness-aware on the phone) |
| News | a bulletin: intro jingle, stories split by chimes, outro | about 1 in 10 songs, between songs like a jingle; prepared a full song ahead on the phone |

The mix comes from a **format clock**: in every 10 songs, 2 straight, 2 station IDs, 3 talk breaks and 3
drop-ins, shuffled. In **program director** mode, Claude places those moments by looking at the songs. On the PC
it also writes a brief for each break (code checks every part of it):

| Part of the brief | Options |
|---|---|
| Length | one-liner 3–6 s, short 7–12 s, standard 13–19 s, long 20–25 s (one long in 8; a longer one after 3 quick ones) |
| Angle | what it's about: a fact, a joke on the title or era, a callback, a tease, the mood |
| Entry (talk breaks) | over the end of the song (as in the table above), from the start of its instrumental outro, or cold (song A ends, he talks, song B comes in) |
| Drop-in spot | anywhere in the song once it's going, not just the last 100 s |
| Second moment | a drop-in earlier in a song that also gets a talk break or ID (about one song in four or five) |

**Lines are prepared before their moment,** because writing and voicing take time:
- **PC:** one song ahead: the next song's lines are written and voiced while this one plays.
- **Phone:** talk breaks 2 minutes ahead (it voices at about 0.42× real time), and news a full song ahead.

**Writing (Claude):**
- **Prompts:** all prompt text is in one place per platform (`rj/prompts.py` and its mirror `Prompts.kt`). The
  persona is identity + the host's personality + shared rules, plus one guide per kind of moment.
- **Code-decided details:** station IDs, time checks, pet names and swearing are rationed in code, not left to
  the model.

## 2. Spotify constraints

| Constraint | What it meant for us |
|---|---|
| **Premium is required** for playback control. | Needed for the whole app. |
| **No raw audio stream** (DRM). | We can't mix the voice into the music. We control Spotify (pause, dip, next) and play the voice separately: audio-focus ducking on the phone, Web API volume on the PC. |
| **Audio features and analysis are closed to new apps** (403). | Song structure comes from **LRCLIB timed lyrics** in their place: where the vocals start, where the hooks are. |
| **Development mode:** max 25 users; extended access is now for organisations; the developer policy forbids overlapping Spotify audio with other audio. | Fine for a personal app, but it rules out a public Play Store version on Spotify (see the Oct 17 notes). |
| **Loopback redirect** `http://127.0.0.1:8888/callback`, PKCE auth. | `_ShowSafePKCE` (PC) and `SpotifyAuth.kt` (phone). |
| **Playlist items come back under `item`** (not `track`); creating playlists needs `POST /me/playlists`. | Handled in `make_test_playlist.py` / `plan_dropins.py`. |
| **The queue endpoint returns ~20 tracks**; the next 2–3 are reliable. | The director looks 4 handovers ahead. |
| **After about a minute paused, Spotify drops the phone as its player** (404 "Device not found"). | A media-key fallback (press NEXT/PLAY on the phone itself) after long news bulletins. |

## 3. Tech choices

| Piece | Choice | Why |
|---|---|---|
| Language | **Python 3.14** (PC), **Kotlin + Jetpack Compose** (Android) | Python for the ML and voice tools; a native app to run on the phone in the background |
| Spotify control | **Web API**: `spotipy` on the PC, plain HTTP on the phone | Controls the normal Spotify app on any device; no player to build |
| Writer (LLM) | **Claude Sonnet 5.5** (`RJ_MODEL`; Opus and Haiku selectable) | Witty, in character, knows music; structured JSON output for drop-ins, the director and news |
| Voice (TTS) | **Kokoro 82M**, local: `kokoro-onnx` (PC), **sherpa-onnx** AAR (phone) | Free, private, good quality; voices can be blended; pitch done by resampling |
| Timing data | **LRCLIB** timed lyrics, cached on disk | Replaces Spotify's closed audio analysis |
| News | RSS feeds + Claude **web search** (`web_search_20250305`) + **Open-Meteo** weather | Free or cheap; dates checked in code from the search results' page age |
| Jingles | **Synthesized from scratch** with numpy (`jingle.py`) | No samples or licences: Karplus–Strong guitars, supersaws, synth brass, timpani… |
| Phone background | Foreground service + partial wake lock; Android audio focus for ducking; `LoudnessEnhancer` | Keeps the show alive with the screen off; radio-style dips |

## 4. Roadmap

**Done:**
- [x] Phases 1–3: Spotify control, text links, voiced links.
- [x] Phase 4, "make it feel like radio": the format clock; talk-overs that hit the post; drop-ins; idents and
  jingles; time-of-day awareness; memory of recent lines.
- [x] The Android app, with settings, loudness-aware dips and a Skip button.
- [x] Three hosts with distinct voices and personas.
- [x] News bulletins with weather.
- [x] The LLM program director.
- [x] TTS experiments: voice blends and pitch, and fp32 vs fp16 vs int8 (int8 turned out slower on this phone).
- [x] A smarter director: lengths, angles, AI-picked spots (drop-ins anywhere, outro and cold entries), two
  moments in one song, one song ahead (PC Nov 10, phone Nov 11).
- [x] No lyric commentary, light dips over instrumental parts, world news, instrumental tracks (Nov 11–13).

**Ideas for next:**
- [ ] Long single-track mixes (an hour-long set as one track): timed spots every 8–12 minutes.
- [ ] Remember what the host said across runs (jokes come back the next day).
- [ ] Lowrider 104.7: G-funk station jingles, a news bulletin with a name, and hip hop news feeds.
- [ ] Parody ad breaks, and call-ins from "listeners" in other Kokoro voices.
- [ ] One shared prompt file for PC and phone (today the prompts are mirrored by hand).
- [ ] Prompt caching for the persona prompts (cheaper, faster).
- [ ] The PC as a voice server for the phone, to take load off the phone's CPU.
- [ ] A voice built from the user's own recordings (the ethical way to learn voice cloning).

## 5. Setup checklist

- [x] Spotify Premium and a developer app (Client ID, redirect `http://127.0.0.1:8888/callback`)
- [x] Python 3.14 + `.venv` (`requirements.txt`); Kokoro files in `models/`
- [x] Anthropic API key in `.env` (never committed)
- [x] Git, with a private GitHub repo (`tkkhhaarree/spotify-ai-rj`)
- [x] Android Studio (its JBR as `JAVA_HOME`), USB debugging, the phone's Kokoro model pushed to its app folder
- [x] Hosts and personas decided (English, three stations)

## 6. Decisions log

| Date | Decision | Reason |
|---|---|---|
| Oct 11 | Python CLI controlling the existing Spotify app, not a player UI | Fastest route to hearing the RJ |
| Oct 11 | Pre-generate each line before its moment | No dead air while the LLM and TTS run |
| Oct 11 | Web API only (no Web Playback SDK) | It controls any device; the SDK only runs in a browser |
| Oct 11 | Local Kokoro TTS over a cloud TTS | Free, private, good enough, and the point was to learn |
| Oct 12 | Android app with on-device Kokoro (sherpa-onnx) | Listen on the phone without the PC |
| Oct 13 | Radio-style talk-over and a swell in place of pause-talk-resume | Sounded like real radio |
| Oct 14 | A format clock (shuffle bag of moments) in place of talking after every song | Variety with an exact mix and no streaks |
| Oct 14 | Timed lyrics (LRCLIB) for drop-ins and hitting the post | Spotify's audio analysis is closed to new apps |
| Oct 15 | Loudness-aware dips via the phone's output meter | Quiet passages don't need a deep dip (recalibrated Oct 17) |
| Oct 15 | Developer-side rates in code; voice and model in `.env`; user tunables in Settings | Clean split of who decides what |
| Oct 16 | Second host Roxy (Neon 101.5); multi-host code | A new persona and station |
| Oct 16 | Claude Sonnet 5.5 for the PC and phone | Good wit at lower cost and latency than Opus |
| Oct 16 | Synthesized jingles (not samples or a music model) | No licences, no big installs; tuned by ear |
| Oct 17 | Personas deepened from GTA hosts' styles, in our own words | Funnier, more distinctive hosts; no copied lines or real people imitated |
| Oct 17 | Pet names and swearing rationed in code | Prompt-only "now and then" didn't hold (pet names in 6 of 6 lines) |
| Oct 17 | int8 Kokoro tried on the phone, then switched off | Saves memory, but 2.6–4.1× slower on this CPU, and a talk break missed its slot |
| Oct 17 | Time checks for when the line airs, rounded in code | Lines were written 2 min early, and Claude's own rounding was wrong |
| Oct 17 | LLM program director, hybrid with the clock's quota and a code feasibility filter | Free choice talked on 18 of 19 handovers; the hybrid kept the mix and placed moments well |
| Oct 17 | News bulletins: feeds + one next-artist story + weather, jingles per station | Real news in the host's words; 1 in 10 songs |
| Oct 17 | No public / Play Store version | Spotify's limits and policy on overlapping audio |
| Nov 2 | Third host Big Smoke (Lowrider 104.7), voice am_adam deep | West Coast hip hop station (user's pick, personal use) |
| Nov 10 | Program director writes a brief: moment + length (one-liner to long) + angle | More dynamic, wittier breaks; the director knows the songs and what was said, so it picks the idea and the size |
| Nov 10 | Longest break 25 s; at most one long break in 8 handovers, enforced in code | User: 25–40 s breaks drag; left free, the director talks long and often |
| Nov 10 | The director picks where he speaks: drop-ins anywhere, talk-break entries (over the end / outro / cold) | User: "the spots are still old"; code finds the possible spots, the AI picks |
| Nov 10 | One song ahead: the next song's lines are written and voiced while this one plays | User's idea: TTS is the slow part; matched by title/artist/length because Spotify swaps copies |
| Nov 10 | Two moments in one song allowed; a longer break after 3 quick ones; station name 1 line in 5, never in a one-liner | User: "it should not be restricted"; the director picked 12 short breaks in a row; the name came up too often |

## 7. Progress log

### 2026-10-11
- Defined the project vision, architecture, Spotify constraints, and roadmap.
- Next: complete the Phase 0 checklist, then build Phase 1 (Spotify auth + now playing).
- Registered the Spotify developer app and saved the Client ID to `.env`, which is git-ignored.
- Phase 1 code written:
  - `.venv` virtual environment with `spotipy` and `python-dotenv` (pinned in `requirements.txt`).
  - `rj/spotify_client.py` handles PKCE login (no client secret needed). The token is cached in `.cache-spotify`.
  - `phase1.py` shows now playing, the device, progress and the next 5 songs, and supports `play`, `pause`, `next` and `prev`.
- To run: `.venv\Scripts\python phase1.py`. The first run opens a browser to log in to Spotify.
- ✅ **Phase 1 verified.** Status, play, pause, next and prev all work on the real account.
- Phase 2 code written:
  - `rj/writer.py` (`RJWriter`) builds a prompt from the song that ended, the next song and the local time, and asks Claude for a 2–4 sentence link. It keeps the last 3 links so the RJ doesn't repeat themselves. The persona is "RJ Nova", a witty late-night host.
  - `phase2.py` polls Spotify every 2s. 30s before a song ends it reads the next song from the queue and writes the link ahead of time, then prints it when the song changes. If you skip to an unexpected song, it writes a fresh link on the spot.
  - `phase2.py --now` writes a single link for the current song → next song, which is handy for testing prompts.
  - Model: `claude-opus-5-5` at low effort (short creative text; low effort keeps it fast). Override with `RJ_MODEL` in `.env`, e.g. `claude-haiku-5-5`. Refusal fallback (`fallbacks: "default"`) is on, plus a plain "Up next…" line if the model still declines.
- ✅ **First RJ link generated** (`phase2.py --now`, Opus 5.5):
  > *Zumba — Don Omar → Closer — Ne-Yo:* "That was Don Omar with Zumba, and if your living room just turned into a dance floor, I'm not judging. It's Sunday evening, so let's keep that energy but slide a little smoother. Here's Ne-Yo from Year of the Gentleman, the one that pulls you right onto the floor, this is Closer."
- ✅ **Watch mode verified.** It caught two song changes in a row, and each link was ready 4–6s after it was requested (Opus 5.5, low effort).
- `phase2.py` now flushes each line as it's printed (`sys.stdout.reconfigure(line_buffering=True)`). This is a precaution for terminals like Git Bash that hold output until the program exits. The "nothing prints" report turned out to be `phase1.py` being run by mistake.
- Note: the Anthropic API is billed separately from Claude Pro (prepaid credits at console.anthropic.com).

### 2026-10-11 (cont.): Phase 3, the RJ gets a voice
- **Choices made:** keep the RJ Nova personality and talk at **every** natural song change. The voice should be a **deep, warm, laid-back male classic-rock DJ** (the vibe of GTA V's Los Santos Rock Radio). We design an original voice in that style; we **don't clone any real person's voice**.
- **TTS engine: Kokoro v1.0** through `kokoro-onnx` (82M parameters, runs on the CPU with ONNX Runtime, free and offline). The model files live in `models/`: `kokoro-v1.0.onnx` (325 MB) and `voices-v1.0.bin` (28 MB). That folder is git-ignored and was downloaded from the kokoro-onnx GitHub releases.
- `rj/voice.py` (`RJVoice`):
  - **Voice blending.** Each Kokoro voice is a *style vector* (an embedding), so a weighted average of two voices gives a new voice, e.g. `am_onyx:70,am_michael:30`.
  - **Deepening.** Kokoro has no pitch control. We resample the output: stretching the waveform by 1/pitch lowers the pitch but also slows it down, so we ask Kokoro to speak faster by the same factor to compensate.
  - Set in `.env` through `RJ_VOICE`, `RJ_VOICE_SPEED` and `RJ_VOICE_PITCH`.
- `voice_audition.py` renders the same line in 8 candidate voices and blends to `samples/*.wav`. On this CPU each takes about 5–7s to generate for about 12s of audio.
- `phase3.py`: about 35s before the end it writes the link (Claude) and renders it (Kokoro). About 1.5s before the end it pauses Spotify, plays the clip, then skips to the next song so it starts from the top. Near the end of a song it polls every 0.25s. Manual skips get no RJ line. If the queue changed after the link was written, it skips that link.
- **Voice picked: `am_michael`** with no blend and no pitch change, at **speed 1.18** (about 20% faster than the samples, then nudged up another 3%, because RJs talk briskly). The audition line went from 13.6s to 11.8s; Kokoro doesn't shorten pauses as much as words. Saved as `samples/9_michael_faster.wav`.
- 🐛 **First live test: the RJ never spoke.** The link was ready in time (text 3.9s + voice 9.7s), but Spotify jumped to the next song **about 6s before `duration_ms`**, so we never reached the 1.5s cut-in point. A progress recording near the end of a song confirmed it: the last reading was 5.97s remaining, then the next song started. The cause is almost certainly Spotify's **Crossfade/Automix**, which the Web API can't read.
  - Fix 1: if the song changes to the one we prepared for, pause it straight away, speak, then `seek_track(0)` and resume, so the next song still starts from the top.
  - Fix 2: the cut-in time is now configurable with `RJ_CUT_IN_SECONDS` (default 1.5). Set it to your crossfade length if you keep crossfade on.
  - Recommended: turn off Crossfade and Automix in Spotify (Settings → Playback) for the cleanest transitions.
- **Radio-style transitions (replaces the pause-then-talk approach and `RJ_CUT_IN_SECONDS`).** The user wants it to sound like real radio:
  ```
  song A ────────────╲ fading ╲__ (paused here if the RJ is still talking)
             🎙️ RJ talking ─────────────────────────╮
                                        song B ▶────┴────── (starts ~2.5s before the RJ finishes)
  ```
  - The RJ starts **6s before song A ends** (`RJ_TALK_OVER_SECONDS`). The voice plays in the background (`RJVoice.start`) while the loop keeps controlling Spotify.
  - **Ducking:** Spotify volume fades to 60% while the RJ talks over music (`RJ_DUCK`; 1.0 turns it off) and fades back up after the RJ finishes. If the device doesn't allow remote volume control (common on phones), ducking switches itself off.
  - If the RJ is still talking when song A ends, Spotify is **paused** 0.6s before our estimate of the end, so Spotify doesn't move on first.
  - **Song B starts 2.5s before the RJ finishes** (`RJ_OVERLAP_SECONDS`), so the intro comes in under the RJ's last words.
  - If Spotify moves on early anyway (Crossfade/Automix), we pause song B, keep talking, then restart it from 0:00 at the overlap point.
- 🐛 **The RJ skipped a link, saying the queue had changed when it hadn't.** At the 6s mark, `queue[0]` was no longer the prepared song: Spotify moves its queue view forward a few seconds before the song actually changes. Fix: at talk-over time, accept the prepared song if it's the queue's `currently_playing` or one of the first 2 queued songs. If it still skips, it now prints what the queue looked like.
- ✅ **First on-air radio transition** (Hungry Eyes → Never Tear Us Apart). The link was ready in 13.7s (text 3.9s + voice 9.8s), there were no errors, and ducking worked on the desktop device:
  > "That was Eric Carmen with Hungry Eyes, straight off the Dirty Dancing soundtrack, and yes, I checked, nobody's putting you in a corner tonight. It's a quiet Sunday at ten past ten, so let's stay in 1987 a little longer. Here's INXS with Never Tear Us Apart, Michael Hutchence at his smoldering best, and wait for that saxophone, it's worth it."
- Next: tune the timing by ear and collect the user's feedback on the transition feel.
- **Persona tweak: wittier, observational humor.** The user wants it funnier, but no forced jokes: running commentary about everyday life and culture. The prompt now asks for "funny friend riffing" observations connected to the music in passing, a dry delivery, no puns, setups or "speaking of" segues, a warm line when nothing funny comes to mind, and varied openings (not always "That was ..."). Sample:
  > "Next is a song written by a guy who, by his own account, had never actually been to Africa, and somehow it's the one tune every person at a party knows every word to, especially the ones who swear they don't. Somewhere a Bluetooth speaker is already bracing for the chorus. Here's Toto, Africa."
- **Song B now swells in under the RJ's closing words.** It used to start at the ducked 60% and jump back to full only after the RJ stopped. Now, when we bring song B in ourselves (Spotify was paused), it starts at **30%** of normal volume (`RJ_SWELL_FROM`) and rises to full in 8 steps over `RJ_SWELL_SECONDS` (default 3.5s; set it to about OVERLAP + 1 so full volume arrives just after the RJ's last word). Volume logic moved into a `Volume` class. A `finally` block always restores the listener's normal volume, even on errors or Ctrl+C.
- **The user tuned the settings by ear** in `.env`: voice speed 1.20, talk-over 8s, overlap 5s, duck 0.5, and the swell set to 6s to match the 5s overlap.
- **Ending of song A felt too exposed.** The music was already fading before the RJ came in. The user raised talk-over to **11s**. They also found the dip under the RJ too deep, since most songs already get quieter as they end, so ducking is now gentle: **`RJ_DUCK=0.8`** (only a 20% dip, and also the new default). The quiet start of song B (30%, swelling up) stays as it is.
  - Idea for later: detect each song's real fade-out by measuring the loudness of the PC's audio output (WASAPI loopback). Spotify's audio-analysis data, which had fade-out timestamps, is closed to new apps.
- **The RJ mentioned the time in almost every link** ("10:43 on a Sunday…", "Quarter to eleven…", "coming up on ten forty-seven…"). The cause: the exact time was in every prompt, and the persona suggested opening with the time and riffing on "Sunday-night feelings". Fix: the exact time is offered only on **every 4th link** (`TIME_CHECK_EVERY` in `rj/writer.py`). The other links get only the day and part of day as background, with an explicit "don't mention the time, day or weekend". In a 5-link test, only links 1 and 5 had a time check.


### 2026-10-11 (cont.): Planning the Android version
- **Goal:** run the RJ alongside the Spotify app on Android (Redmi Note 11T 5G, Dimensity 810), as a background service with an "RJ on air" notification.
- **Planned design: a native Kotlin app**
  - Spotify **App Remote SDK** for live player state and play/pause/skip. The **Web API** reads the queue, since App Remote can't.
  - Android **audio focus** dips Spotify while the RJ talks. The OS fades it smoothly, unlike stepping the volume through the Web API, and it works on phones where Web API volume control is blocked.
  - Claude API for the lines, using the same persona.
  - **Kokoro on the phone through sherpa-onnx**, with a cloud voice kept as a backup in the design.
  - Xiaomi needs Autostart turned on and battery saver set to "No restrictions", or MIUI/HyperOS may kill the service.
  - Rejected: Python in Termux (audio libraries and Kokoro are hard to set up there, and Android kills background processes); keeping the brain on the PC (the voice would come from the PC speakers).
- **On-phone voice benchmark**, using the official sherpa-onnx "Next-gen Kaldi" TTS engine APK 1.13.8 for arm64:
  - `kokoro-int8-multi-lang-v1_1` is the Chinese-focused v1.1 model and has **no `am_michael`**; it only offered female voices.
  - `kokoro-multi-lang-v1_0` (fp32) has `am_michael` as **speaker ID 16**. Confirmed correct by ear.
  - Speed: a 29-word sentence (about 9–10s of speech) took **about 13–14s** to generate, roughly **1.4× slower than real time**. A full 2–4 sentence link should take about 18–22s, plus about 4s for Claude.
  - Takeaway: workable if we render the **whole clip ahead of time** (start about 60–90s before the song ends), not sentence by sentence as the demo app does. Possible speed-up later: make our own **int8 version of v1.0** (onnxruntime dynamic quantization), which is a good ML learning exercise.

### 2026-10-12: Android Phase 1, logging in and controlling Spotify
- **Setup:** Android Studio at `D:\Android Studio` (bundled JDK 25). SDK at `%LOCALAPPDATA%\Android\Sdk` (platform android-37, build-tools 36). The phone is a Redmi Note 11T 5G (21091116AI, Android 11 / API 30, MIUI 12.5, arm64-v8a), connected with USB debugging. MIUI also needs **Install via USB** turned on, and each install must be confirmed on the phone.
- **Project:** `android/` was created from Android Studio's Empty Activity template (Compose, AGP 9.4, Gradle 9.6, compile/target SDK 37, min SDK 26). The package is the default `com.example.spotifyrj`. Building from the terminal works: `JAVA_HOME="D:/Android Studio/jbr" ./gradlew.bat assembleDebug`, then `adb install -r app/build/outputs/apk/debug/app-debug.apk`.
- **Config is shared with the Python app:** `app/build.gradle.kts` reads the root `.env` and passes `SPOTIFY_CLIENT_ID` and `SPOTIFY_REDIRECT_URI` into `BuildConfig`.
- **Login:** `spotify/SpotifyAuth.kt` does Authorization Code + PKCE. Spotify only allows HTTPS or loopback-IP redirect URIs, so during login the app runs a **one-shot HTTP server on the phone at 127.0.0.1:8888** and opens the login page in a Custom Tab (`androidx.browser` 1.9.0). This reuses the redirect URI already registered for the PC app, so the dashboard didn't need changing. Tokens are stored in SharedPreferences and refreshed automatically.
- **API:** `spotify/SpotifyApi.kt` wraps the same endpoints as the Python app: me, player, queue, play, pause, next, previous.
- **UI:** `MainActivity.kt` (Compose) shows the account, now playing with a progress bar, device and volume, Up next (5), playback controls and log out. It polls every 2s.
- ✅ **Working on the phone:** login, now playing, queue, play/pause/next/prev.
- 🐛 Fixed: a brief "cannot be converted to JSONObject" error after each control. Playback commands reply with a non-JSON body, so we now parse only bodies that start with `{`.

### 2026-10-12 (cont.): Android plan (agreed) and step 1, Claude on the phone
- **Agreed plan:**
  1. Claude writes lines on the phone ("Write an RJ line" test button).
  2. Kokoro on the phone through sherpa-onnx ("Speak it" button, then measure).
  3. A background foreground service runs the on-air loop: prepare about 75s before the end, talk over the fade, pause if needed, bring in song B.
  4. Polish: settings screen, notification Start/Stop, Xiaomi Autostart and battery settings.
  - Later: an int8 Kokoro, a cloud voice fallback, App Remote SDK.
- **Decisions:**
  - Copy the voice model (about 350–400 MB) to the phone over USB once instead of packaging it in the APK. Download on first launch later.
  - Dipping Spotify uses Android **audio focus**, so the OS decides how deep the dip is and the exact `RJ_DUCK`/`RJ_SWELL_FROM` values don't apply. The swell: start song B while focus is still held, then release it so Android raises the volume smoothly.
  - The API key is compiled into the app from `.env`. Personal build only; don't share the APK.
- **Step 1 done (code):**
  - Added **`com.anthropic:anthropic-java` 2.68.0** (the official Java SDK, about 12 MB, so the APK went from 12 to 24 MB).
  - `app/build.gradle.kts` now also reads `ANTHROPIC_API_KEY` and `RJ_MODEL` from `.env` into `BuildConfig`.
  - `rj/RJWriter.kt` is a straight Kotlin port of `rj/writer.py`: the same persona, a time check every 4th link, the last 3 links as memory, `claude-opus-5-5` at low effort, and refusal fallback via `fallbacksDefault()` plus the `server-side-fallback-2026-07-01` beta (found with `javap` on the SDK jar).
  - The main screen has an **"Write an RJ line"** test button that shows the line and how long it took.
- ⚠️ Mishap: a scripted edit of `MainActivity.kt` crashed partway through (an emoji escaped as surrogates) and **left the file empty**. It was rewritten from the last known content. This is a reason to put the project under **git**.

### 2026-10-12 (cont.): Android step 2, Kokoro on the phone
- Claude on the phone takes **about 5–7s** per line, similar to the PC.
- **sherpa-onnx 1.13.8** isn't on Maven Central. Its AAR comes from GitHub releases and is checked in at `android/app/libs/sherpa-onnx-1.13.8.aar` (50 MB, all ABIs). The build keeps only `arm64-v8a` (`ndk.abiFilters`), giving an APK of about 56 MB, mostly ONNX Runtime. The Kotlin API was found with `javap`: `OfflineTts(assetManager = null, config)` loads from file paths, and `generate(text, sid, speed)` returns `GeneratedAudio(samples, sampleRate)`.
- **Model:** sherpa-onnx's `kokoro-multi-lang-v1_0.tar.bz2` (350 MB, from the `tts-models` release). Only the English files were copied with `adb push` to `/sdcard/Android/data/com.example.spotifyrj/files/kokoro/`: `model.onnx`, `voices.bin`, `tokens.txt`, `lexicon-us-en.txt` and `espeak-ng-data/` (362 MB). The Chinese `dict/` and `lexicon-zh`/`gb-en` were skipped. Note: `adb install -r` keeps these files, but uninstalling the app deletes them.
- `rj/RJVoice.kt` loads Kokoro with speaker 16 (`am_michael`) at `RJ_VOICE_SPEED` from `.env`. It renders the **whole line** before playing it, then plays it through `AudioTrack` (float PCM) while holding **`AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK`**, so Android dips Spotify and restores it afterwards.
- **First on-phone result:** Michael's voice is correct. **18.9s of audio took 43.9s to generate (2.33× real time)** with 2 threads, and loading the voice took 5.4s. That's slower than the demo app (about 1.4×). Together with Claude's 5–7s, that's about 50s per link, which would still fit in a 75s head start, but only just.
- **Spotify dip through audio focus: sounded OK.** But the voice was a bit quiet, so we added **`RJ_VOICE_GAIN=1.25`**: the voice is boosted 25%, capped below the clipping point (0.98 ÷ peak).
- **Thread experiment:** the screen now has a thread picker (2/4/6/8) and a list of timing results. Changing it reloads the model, so each run is measured on the same line. The Dimensity 810 has 2× Cortex-A76 (fast) and 6× A55 (slow) cores, so more threads may or may not help.

### 2026-10-12 (cont.): Android step 3, the RJ on air in the background ✅
- **Thread experiment result:** 2, 4 and 6 threads all ran at about 2.2× real time (17.4s of audio in 38.3s), so threads aren't the bottleneck. The likely cause is fp32 weights limited by memory bandwidth (an educated guess, not measured). The next lever is an **int8 model**, kept for a later experiment. The default stays at 2 threads.
- **Code:**
  - `rj/RJ.kt` holds the app-wide shared **voice** (the 330 MB model is loaded once), the **writer** (shared line memory), and the `onAir`/`status` StateFlows.
  - `rj/OnAir.kt` is the show loop, ported from `phase3.py`. It polls every 2s, or every 0.25s near the end. At **`RJ_PHONE_LEAD_SECONDS` (90)** before the end it starts writing and voicing the link in a **background coroutine**, so the 40s of voicing doesn't block polling. At `RJ_TALK_OVER_SECONDS` before the end it checks that the prepared song is "near the front" of the queue, then goes on air: it pauses song A at its end if the RJ is still talking, and brings in song B `RJ_OVERLAP_SECONDS` before the RJ finishes (`next`, or `seek 0` + `play` if Spotify moved on early). A link that's ready late is played when the song changes.
  - `RJVoice.Playing` plays in the background while holding `AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK`. If Spotify grabs focus back when song B starts, it **immediately re-requests focus** so Spotify stays ducked until the RJ's last word. Releasing focus then gives the smooth swell. Generation is serialized with a `Mutex`.
  - `rj/RJService.kt` is a **foreground service** (`mediaPlayback` type) with an "RJ Nova is on air" notification that shows live status and has a **Stop** action. It holds a partial wake lock. The app was added to the Doze whitelist with `adb shell dumpsys deviceidle whitelist +com.example.spotifyrj`.
  - The main screen has **Start RJ / Stop RJ** and a live status line. The thread picker is disabled while on air.
- **Install hiccup:** MIUI silently turned **Install via USB** off again, so `adb install` failed with `INSTALL_FAILED_USER_RESTRICTED` and no prompt. Workaround: `adb push` the APK to `/sdcard/Download/` and install it from the phone's File Manager.
- ✅ **First on-phone show:** two transitions (Somebody → Loverboy → Tarzan Boy, plus a deliberate replay of Loverboy). Links took about 38–43s to prepare (text 2–6s, voice 33–39s), well inside the 90s lead. No errors. Sample:
  > "Bryan Adams with Somebody, from back when finding your somebody meant hanging around the same roller rink every Friday and hoping they noticed your jacket. Now it's three swipes and a scheduling conflict. Thirteen past eight on a Monday, and here's Billy Ocean with Loverboy."
- Note: pressing the test "Speak it" during the show waits for the voice lock and runs slower (3.7× real time measured).
- Spotify reports the phone (`21091116AI`, Smartphone) at volume 100, so **Web API volume may work on the phone** too. That's a fallback if audio-focus ducking isn't precise enough.
- **Cleanup:** the thread picker and timing list were removed at the user's request. Kokoro is fixed at **2 threads** (`RJVoice.NUM_THREADS`). The test "Speak it" still shows a single timing line.
- Seen during the show: occasional `Polling failed: java.net.SocketException: Software caused connection abort`. That's the phone's network briefly dropping (e.g. a Wi-Fi/mobile switch), not a code bug; the loop just retries 2s later.

### 2026-10-12 (cont.): Android settings screen and a louder RJ
- **Why the RJ sounded quiet:** the RJ plays on the same media volume as Spotify, so the phone's volume buttons scale both. The real issue was loudness: Michael's clips average about **−24 dBFS RMS** (peak about −3.6 dBFS), while mastered music sits around −8 to −12 dBFS. That puts the voice about 12–16 dB under the music. The old peak-capped ×1.25 gain only added about 2 dB.
- **Fix:** peak-normalize each clip to 0.95, then play it through Android's **`LoudnessEnhancer`** audio effect, which boosts and compresses/limits so it doesn't clip. This is radio-style voice processing. The boost is adjustable (default **+8 dB**). `RJ_VOICE_GAIN` was removed.
- **Settings screen** (`SettingsScreen.kt`, saved in SharedPreferences through `rj/RJSettings.kt`, defaults taken from `.env` at build time). Changes apply to the next link without restarting:
  - Voice: volume boost (0–15 dB), speed (0.8–1.6×), and a **Test voice** button.
  - Transitions: RJ starts X s before the song ends, the next song starts X s before the RJ finishes, the next song stays dipped X s after the RJ finishes (new: `holdDipSeconds`, default 0.5), and the prepare-ahead lead.
  - Writing: time check every Nth link, and the Claude model (Opus 5.5 / Sonnet 5.5 / Haiku 5.5).
  - Reset to defaults.
  - Limitation (stated on screen): with audio-focus ducking, **Android decides the dip depth and fade speed**. The settings control *when* each part happens.
- Removed the "Write an RJ line" and "Speak it" test buttons. The main screen is now Start/Stop RJ, status, now playing, controls and up next.
- Side note: the **PC's spotipy login hung** while renewing its token (the cached access token had expired, and the refresh never returned). Run `phase1.py` to log in again before using the PC version. A test of whether Spotify's Connect volume on the phone maps to Android media volume was therefore not done; the phone's media volume was confirmed unchanged (9/15 over Bluetooth A2DP).

### 2026-10-12 (cont.): Transition bleed diagnosis and a sturdier Spotify login
- **Reported:** sometimes a moment of song A or song B "bleeds" and then stops while the RJ is still talking.
  - Likely cause: the pause for song A was aimed 0.6s before an end time estimated from a possibly stale progress reading, and early switches were only checked every 1s. If Spotify reached song B first, up to about 1s of it played (ducked) before we paused it.
  - Changes: re-measure song A's position right before going on air, correcting for request latency (midpoint of the request). Pause **1.5s** before the end (`PAUSE_GUARD_MS`; that bit of song A is already under the RJ). Check for an early switch every **0.3s** while the RJ talks.
  - New **timestamped transition log** (`[+NNNNms]` lines): RJ start (speech length and time to the end of song A), planned pause, early switch detected, song B start method, RJ finished, dip released, and Spotify taking audio focus back.
  - Suggested test pair: Blur "Song 2" (abrupt loud ending), then Ramones "Blitzkrieg Bop" (loud from the first second). Check that **Crossfade/Automix are off** in Spotify's mobile settings.
- **Login expiry fix:** the screen and the service each had their own `SpotifyAuth`, so two refreshes could race. Spotify rotates refresh tokens, so one could end up holding a dead token. Now:
  - `SpotifyAuth.get()` is a **singleton**, and refreshes go through a `Mutex`. Tokens are saved with `commit()`.
  - Network errors during refresh are **retried** (4 attempts with backoff). Only a 400/401 from the token endpoint counts as "login expired".
  - A **401 from the API** triggers a forced refresh and one retry.
  - Requests now have 10–15s timeouts.
  - When the login really has expired: the auth state flips to logged out with the message "Spotify login expired. Please log in again.", which the screen shows with the login button. The show stops with "Stopped: …" in the notification and status.
  - The screen shows "✓ Logged in to Spotify as …". "Log out of Spotify" also stops the RJ.
- **Test transition, Song 2 → Blitzkrieg Bop** (settings: talk-over 12s, overlap 5s, hold 0s). The timestamped log matched the plan: RJ start (13.8s speech, song A ending in 10.1s) → planned pause at +9.6s (1.5s before the end, with no early switch by Spotify) → Spotify took audio focus at +10.45s and we re-requested → song B under the RJ at +10.6s → RJ finished at +14.3s → dip released immediately (hold = 0).
  - Finding: the **actual overlap was about 3.6s instead of 5s**, because starting song B costs about 1s of Spotify round trips. Fix: `OnAir` now **learns that start-up latency** (smoothed: 0.6×old + 0.4×new, starting at 1s, capped at 3s) and starts song B that much earlier. The log line now shows how far before the RJ's end song B started and how long it took.
  - A possible bleed point to listen for: song B may be at full volume for a split second between Spotify taking focus and our re-request.
- ⚠️ **MIUI "SwipeUpClean" kills the whole app, including the foreground service**, when it's swiped away from Recents (`ActivityManager: Killing … SwipeUpClean`). Fix on the phone: **lock the app in Recents** (long-press the card, then the lock icon), plus Autostart on and Battery saver set to No restrictions. No code-side fix for this on MIUI.
- Minor: the screen's polling no longer logs "The coroutine scope left the composition" as a failure (cancellation is rethrown).
- ✅ **Natural transition confirmed by ear** with **talk-over 10s**, overlap 5s, hold 0s (Song 2 → Blitzkrieg Bop): the RJ started with 8.8s of song A left and 13.1s of speech. Song A played to its real end under the RJ, and Spotify started song B by itself, dipped under the RJ's last ~4s. No pause or skip was needed. User: "this was good". With typical 13–15s lines, a talk-over of about 10s gives this no-pause path most of the time. The pause path only kicks in for long lines.
  - Voicing time varied: 33–40s usually, but 51.9s once (a longer line and/or a warm phone). Still within the 90s lead. This is a point in favour of the int8 experiment.
  - Small factual slip noticed: "Blitzkrieg Bop … kept it under two minutes … never needed a second verse" (it's about 2:12 and has verses). A possible later improvement is tightening fact-checking in the prompt.

### 2026-10-13: Loud-ending playlist test (log: `logs/transition-test-2026-10-13.log`)
- **Playlist** (loud start and loud abrupt ending, for hearing bleeds): Blur – Song 2, Ramones – Blitzkrieg Bop, Queen – We Will Rock You, The Clash – Should I Stay or Should I Go, Joan Jett – I Love Rock 'n' Roll, Arctic Monkeys – I Bet You Look Good on the Dancefloor, AC/DC – Highway to Hell, The Hives – Hate to Say I Told You So, Ramones – I Wanna Be Sedated, Green Day – Basket Case. Settings: talk-over 10s, overlap 5s, hold 0s.
- **T1 Song 2 → Blitzkrieg Bop:** 10.0s of speech with 9.1s left → natural path (song A played out, song B started by itself under the RJ). ✅
- **T2 Blitzkrieg Bop → We Will Rock You:** 14.7s of speech with 9.0s left → pause path. Paused 1.3s before the end, Spotify took focus and we re-requested, and **song B started 4.9s before the RJ ended (target 5s, start-up took 1066ms)**, so the latency compensation works. ✅
- **T3 We Will Rock You → Should I Stay or Should I Go: ❌ bug.** Song A was paused as planned, and about 1s later `next` failed with **404 `NO_ACTIVE_DEVICE`**: Spotify had dropped the paused phone as its active player. The exception reached the outer catch, which **stopped the RJ mid-sentence**, and the resume `play()` failed the same way, so **the music stayed stopped**.
  - Likely trigger: MIUI freezing the paused Spotify app in the background (Spotify needs "No restrictions" battery too).
  - Fixes: `Playback.deviceId` is now parsed. Playback commands accept `device_id`. `SpotifyApi.transferTo()` (PUT /me/player) re-activates a device. `OnAir.onDevice()` retries a command on the phone after waking it when Spotify says `NO_ACTIVE_DEVICE`. Spotify errors during a transition are caught inside, so **the RJ always finishes his line**. After the RJ ends, if the music isn't playing, it's resumed on the phone.
- Writing notes from this run: a time check of "12:09" when it aired at 12:11 (the time is captured when the line is written, about 1.5 min earlier). A factual slip: "Joe Strummer" sings Should I Stay (it's Mick Jones).
- **Rerun with the fix (T3–T9), all ✅:** 7 transitions in a row with no errors. The RJ never cut off and the music always resumed. Song B came in **4.9–5.0s** before the RJ ended (one at 4.5s), with start-up latency a steady 1.06–1.18s. The planned pause landed 1.3–1.5s before the end every time, and Spotify never jumped ahead. "No active device" didn't recur (Spotify's battery saver was set to No restrictions). Preparation took 36–60s.
  - Most lines ran 15–20s, longer than expected, so the pause path was the norm at talk-over 10s.
  - **User verdict: "the transitions were pretty good."** Transition mechanics are considered done for now. RJ behaviour and persona (line length, fact accuracy, time-of-day consistency such as a "before coffee" joke at 12:32 a.m.) will be a separate discussion.

### 2026-10-13 (cont.): Project under git and on GitHub
- `git init` at the project root (branch `main`) covers **both the PC and Android versions**. The local identity for this repo is Tarun Khare <tarunkhare54321@gmail.com>.
- **Not tracked:** `.env` (API key, client ID), `.cache-spotify` (login tokens), `.venv/`, `models/` (Kokoro files, ~350 MB), `samples/`, `logs/` (phone logs include other apps' activity), and Android build outputs/`local.properties`. Tracked: `.env.example` for setup.
- `.gitattributes` normalises line endings (`gradlew`/`*.sh` keep LF, `*.bat` CRLF, binaries marked binary).
- The secret scan before the first commit found no API keys, tokens or client ID in the 73 tracked files.
- The sherpa-onnx AAR (50 MB) is committed so the Android app builds from a clean checkout (under GitHub's 100 MB file limit).
- Pushed to the **private** repo **https://github.com/tkkhhaarree/spotify-ai-rj** (unauthenticated API returns 404).
- To rebuild from a fresh clone: copy `.env.example` to `.env` and fill it in, create the venv + `pip install -r requirements.txt`, download the Kokoro model files into `models/` (PC), and `adb push` the sherpa-onnx Kokoro files to the phone (see the Android step 2 notes).

### 2026-10-13 (cont.): The RJ gets a radio station, Midnight Amp 88.8 FM
- Real RJs do more than introduce songs: they belong to a station and drop its name and tagline now and then. Picked from a shortlist: **Midnight Amp 88.8 FM**, a fictional late-night station for 70s–90s rock and rock 'n' roll. Taglines: "Loud after dark." / "The amps stay warm all night." / "Rock 'n' roll, after hours." The RJ (RJ Nova, Michael's voice) is its late-night host. Other RJs and stations with different themes may come later.
- **Developer-side, not user settings** (user decision): station details and how often things happen live in code, in `rj/station.py` (PC) and `rj/Station.kt` (Android), which mirror each other. Station ID on about **1 link in 3** (`STATION_ID_EVERY`), with a tagline on **half** of those (`TAGLINE_EVERY`, rotating through the list). Time check **1 in 4** (`TIME_CHECK_EVERY`). The **"Time check" slider was removed from Settings** for the same reason.
- How it works: like the time check, the writer tells Claude per link either "work in a station ID (with/without the tagline …)" or "don't mention the station name in this link". The persona now places RJ Nova on the station and asks for the frequency in words ("eighty-eight point eight") so the TTS reads it naturally. Off-genre songs: "just roll with it".
- PC test of 6 links: station ID with tagline on link 2 ("Midnight Amp, eighty-eight point eight, loud after dark."), station ID plus time check on link 5, and none on the others. ✅

### 2026-10-13/14: Mid-song drop-ins (PC prototype)
- **Idea (user):** real RJs don't only talk at the switchover. Near the end of a song they lower the music during a closing hook or chant ("I get knocked down…", Rebel Yell's "more, more, more", The Look's "na-na-na"), say a line or two, and bring it back up. Topics are free, not only "that was / here's", and run 5–15s depending on mood. The switchover link becomes optional.
- **Finding the moment:** Spotify's audio analysis is closed, we can't analyse Spotify's audio on the phone, and Claude guessing timestamps from memory is unreliable. Chosen approach: **timed lyrics from LRCLIB** (free, no key) for the last ~100s, with no-vocal gaps marked, given to **Claude, which picks the moment or skips** and writes the line. Structured output gives moment, reason, drop_in, start_seconds, window_seconds and line. Guidance: prefer hooks, chants and closing choruses; avoid solos (a gap can be a solo, e.g. Rebel Yell 2:29–3:05), quiet or emotional passages and the very end; silence is fine.
- **Code:** `rj/lyrics.py`, `RJWriter.plan_drop_in()` (shares persona, station and time rules; topic rotation; leaves the next-song intro to the switchover unless that's the topic), `make_test_playlist.py` (private playlist **"Midnight Amp - drop-in tests"**, 15 songs; `POST /me/playlists`, since `/users/{id}/playlists` returns 403, and playlist items now come back as `item`), `plan_dropins.py` (dry run with voiced WAVs), and **`phase4.py`** (live: plans in the background at song start, dips Spotify to 50%, talks, raises it again; falls back to the phase-3 link when there's no drop-in; `--jump` test mode).
- **Dry run:** good picks, e.g. Tubthumping 3:22.8 in the "knocked down" chant, Rebel Yell 4:14 "she want more", The Look 2:52 "na-na-na". It ended the We Will Rock You drop-in before Brian May's solo and skipped Highway to Hell's solo on its own. It **skipped** Song 2 and Nothing Compares 2 U (*"Talking over Sinéad's voice here would break the spell"*). It picked November Rain's post-solo "everybody needs somebody" chant (debatable). Lines ran 9.7–14.9s, and all fitted.
- 🐛 **"No timed lyrics" for many songs during live runs:** name matching was fine (14/15 found by exact lookup, Tubthumping via search with an identical length). The real issue was a **slow or flaky connection to LRCLIB** (replies of 6–32s and connect timeouts) against a 10s timeout, with network errors reported as "no lyrics". Fixes: a 25s timeout with 3 attempts, honest statuses (found / not found / couldn't reach the lyrics service), an **on-disk cache per Spotify track** (`cache/lyrics/`, git-ignored), and **prefetching the next song's lyrics** while the current one plays. The whole test playlist is now cached (15/15).
- **Live `--jump` run with cached lyrics:** strong picks (Tubthumping "knocked down" chant, Rebel Yell "more, more, more" at 4:03, The Look "na-na-na" 2:52, a Ramones "Hey ho" chant, We Will Rock You ending before the solo). Song 2 skipped. Lines ran 7.5–9.9s after the new **5–10s guideline** (user: drop-ins short, switchovers can stay longer). User feedback: Spotify dipped too low, so `DROPIN_DUCK` went 0.5 → **0.65**.
- 🐛 **`phase4.py` froze (no output) on Highway to Hell** while Spotify kept playing. Cause: the PC token expired about then, and **spotipy's PKCE token refresh has no network timeout by default** (`requests_timeout=None`), so a stalled refresh request waited forever. Also, a failed refresh makes spotipy fall back to its interactive browser login, which silently waits for a redirect. Same root cause as the earlier PC "hang".
  - Fix in `rj/spotify_client.py`: `_ShowSafePKCE` gives the refresh a **15s timeout and 4 attempts**. After the initial login, a dead login **raises `SpotifyLoginExpired`** ("run phase1.py") instead of opening a browser. The API client has a 10s timeout, and **429 isn't auto-retried** (spotipy would otherwise sleep silently for the whole Retry-After).
  - `phase4.py`'s loop now logs "Spotify unreachable, retrying" on network/Spotify errors instead of freezing or crashing.
- **Time check frequency: 1 in 4 → 1 in 6** (`TIME_CHECK_EVERY`, PC and Android).

### 2026-10-14: Prompt rework, all PC prompt text in `rj/prompts.py`
- **Why:** the persona had grown rules that only fit one kind of moment, and drop-ins had to override them. "2 to 4 sentences, 10–20s" vs the drop-in's 5–10s; "name the next song" vs the drop-in's "don't introduce the next song"; "between songs you speak one short link" while he now also talks over songs; "in this link" wording everywhere.
- **New structure:** **`rj/prompts.py` holds every piece of text sent to Claude** on the PC:
  - `PERSONA` is character and style only: who he is, humour, facts, frequency in words, plain spoken English for TTS. No lengths, no structure.
  - **One guide per moment**, each with its own length and structure rules. `SWITCHOVER_GUIDE`: 10–20s, introduce the next song, vary openings. `DROP_IN_GUIDE`: pick the moment, 5–10s guideline, don't recite lyrics.
  - Small templates for the per-request pieces: time check / part of day, station ID (none / plain / tagline), recent lines, drop-in song/lyrics/timing/topic, and the refusal fallback.
  - `rj/writer.py` now holds **only logic**: which instruction when, counters, calling Claude. It also uses one counter for everything he says ("lines said") across switchovers and drop-ins.
- 🐛 **"Morning" after midnight:** the part of day treated 00:00–11:59 as "morning", which explains the "before coffee" joke at 12:32 a.m. Now 00:00–04:59 is "late night, after midnight".
- **Android** `RJWriter.kt` mirrors the new `PERSONA` + `SWITCHOVER_GUIDE`, the neutral wording and the late-night fix (builds; not yet installed on the phone).
- Live check: drop-in 24 words (~8s) on Tubthumping's chant with a time check; switchover 61 words (~18s) introducing Rebel Yell with a station ID and tagline.
- **Drop-in timing within the moment (user):** don't come in the instant the hook starts; let it land and talk over the middle. The guide now says so ("for a repeating hook, let it go round once"). The schema now returns **`moment_start_seconds` / `moment_end_seconds` / `start_seconds`** (replacing the ambiguous `window_seconds`). `fit_drop_in()` in `rj/writer.py` checks it against the voiced line's real length: at least `SETTLE_IN_S` = 2.5s into the moment, moved earlier if the line would overrun the moment's end, with a note when adjusted. The logs show "moment A–B, RJ in at X". Dry run: he came in **2.5–13.8s into each moment**, and all lines finished inside it (no adjustments needed). Note: Song 2 wasn't skipped this run (picked 1:24–1:46); Claude's picks vary a little between runs.

### 2026-10-14 (evening): `--jump` test of drop-ins, louder PC voice
- **Test run (user):** a drop-in spot was found in **almost every song** (18 of 20 played). The only skips were Song 2 (*"the woo-hoo chorus is the explosive moment everyone waits for"*) and Nothing Compares 2 U. It came in 2.5–16s into each moment; lines ran 6.8–12.1s. One timing correction by `fit_drop_in` (The Hives: moved earlier to finish inside the moment). It handled songs beyond the test playlist too (White Wedding, Gimme All Your Lovin', It's My Life, We Built This City, Da Ya Think I'm Sexy?, Shout). The user changed the station frequency to 98.8 and set `DROPIN_DUCK` to 0.80.
- **PC voice +20%:** new `RJ_VOICE_GAIN=1.2` in `.env`, applied in `RJVoice.synth()`, with a soft limiter above 0.9 so rare peaks round off instead of clipping. Measured: peak 0.72 → 0.86, loudness −24.2 → −22.6 dBFS (+1.6 dB).
- Stray quote marks around or after Claude's lines are now stripped before voicing (`_clean()` in `rj/writer.py`).
- Clarified: when there's no good drop-in spot, normal mode plays the regular switchover link. `--jump` just skips to the next song. Since drop-ins now happen on most songs, switchover links have become rare (open design question: add an occasional short line or station ID at the switchover after a drop-in?).

### 2026-10-14 (evening): Format clock, a mix of moments like real radio
- **Discussion:** in real radio (general convention), most transitions have no talk or just a station jingle. Hosts talk every 2–4 songs, mostly at song edges: over the outro, and over the next song's intro, finishing as the vocals start (**"hitting the post"**). Talking over vocals is generally avoided, so a drop-in on nearly every song is more talkative than real radio. **User chose a talkative mix:** straight 20%, station ID 20%, talk break 30%, drop-in 30%.
- **`station.FORMAT_MIX`** (counts out of 10) + **`rj/format_clock.py`**: a **shuffle bag** (fill with 2/2/3/3, draw in random order, refill), so every 10 songs get exactly the mix with no long streaks.
- **`station.IDENTS`**: short idents ("Midnight Amp, ninety-eight point eight. Loud after dark." …), voiced once at startup and played 1.5s before the song ends, under a small dip, as the next song starts by itself.
- **Talk break, hitting the post:** `lyrics.first_vocal()` takes the next song's first sung line from its timed lyrics. Claude gets `SWITCHOVER_HIT_THE_POST` ("aim for ~10s + intro, last word as the vocals come in"). After voicing, he starts `speech − intro` seconds before song A ends (clamped 2–25s), song A plays out and song B starts by itself (`phase3.on_air(..., overlap=0, pause_song_a=False)`), so B's vocals land as he stops. Intros are capped at 25s; songs whose vocals start within 1.5s get a normal link. Examples: Rebel Yell's vocals start at 23.9s, Blitzkrieg Bop at 22.8s, The Look at 45.9s (capped), Basket Case at 0.05s (normal link).
- **Drop-in with no good spot → talk break** instead.
- `phase4.py` restructured around the clock: each song's ending kind is logged ("→ ending: talk break"); one background worker prepares drop-ins, talk breaks and idents; `--jump` skips to before a drop-in, or to 50s before the end for the other kinds.
- ✅ **User feedback on the format-clock `--jump` run: talk breaks that hit the post are "really coming good".** (Test playlist extended to 20 songs with long-intro tracks; `first_vocal()` now skips credit lines such as "☆Nirvana - Smells Like Teen Spirit"; `--jump` holds after a talk break or ident until the next song's vocals have landed.)
- **Station IDs:** they felt like they came after the song had ended (many songs fade or go near-silent in their last seconds), so `IDENT_OVER_A_S` went 1.5 → **3.5s** before the end. The idents were rewritten **longer and more varied**, with "you're tuned in to / you're listening to / stay right where you are / still with us?" lead-ins: 6 variants, **3.9–5.2s** each (was about 2.5–3.5s). The talk-break log now says "vocals start straight away" instead of "unknown" when the next song opens with vocals.
- ✅ **User: talk breaks "landed good", and their endings matched the next song's vocals pretty accurately.** Hitting the post from timed lyrics (first sung line) plus timing the start from the voiced line's real length (`speech − intro` before the end, song B starting by itself) works in practice. Talk-break length (18–26s) is kept as is.

### 2026-10-14 (late): Android catches up with the PC: format clock, idents, talk breaks, drop-ins
- **Goal:** bring the phone app in line with `phase4.py`, and rework its screens where the new show changes what the settings mean. Built and checked on the PC; **not yet installed on the phone** (it wasn't connected).
- **Ported (each file mirrors its PC counterpart):**
  - `Station.kt`: now **98.8 FM** (it still said 88.8), plus `FORMAT_MIX` and the 6 `IDENTS`.
  - `FormatClock.kt` (shuffle bag, `Moment` enum), `Prompts.kt` (all of `rj/prompts.py`; `RJWriter.kt` now holds only logic, like `writer.py`), `Lyrics.kt` (LRCLIB with retries, honest statuses and a per-track cache in the app's files, `ending_excerpt`, `first_vocal` with credit-line skipping).
  - `RJWriter.kt`: `planDropIn` (structured output through the Java SDK's `BetaJsonOutputFormat`, medium effort), `writeLink` with hit-the-post timing, `fitDropIn`, `clean()`, and one "lines said" counter for everything.
  - `OnAir.kt` is now the phase-4 show. On each song change it deals the ending from the clock, prefetches the next song's lyrics, and plans drop-ins in the background. Talk breaks hit the post (`speech − intro` before the end, so song A plays out and song B starts by itself) and fall back to a normal link when the vocals start straight away. Idents start 3.5 s before the end. The transition engine is the tested one, with its pause guard, learned start-up latency and no-active-device recovery. `goOnAir` now waits for the exact start time itself, from a fresh position reading.
- **Phone-specific choices:**
  - **Talk breaks are prepared 120 s ahead** (new setting, which replaces `RJ_PHONE_LEAD_SECONDS`). A talk break timed to a long intro can run 30 s+, and the phone voices at ~2.2× real time.
  - **Idents are voiced once and kept on the phone** (`RJVoice.synthCached`, keyed by text + voice speed), so later shows don't spend ~70 s voicing them. Until the first voicing finishes, a station ID ending becomes a straight segue.
  - A talk break that's ready too late to hit the post runs as a normal link. If Spotify has already moved on, it uses the old "pause song B, talk, restart it" path.
  - **Drop-in dip:** Android's audio-focus dip by default: focus first, then the voice 0.6 s later. An experimental **Spotify volume** mode (level slider, default 80% like the PC) uses Web API volume and falls back to Android's dip if the phone refuses. Untested: if Spotify's volume moves the phone's media volume, the RJ gets quieter too.
- **Screens:**
  - Main screen: a **Test mode** switch (the PC's `--jump`). In test mode, talk breaks and idents are prepared straight away and the app jumps once they're ready. The main screen also shows this song's ending ("Drop-in at 3:58.0 (moment 3:51.7–4:19.0)") and an **on-air log** of recent events, so a test can be read without logcat.
  - Settings, reorganized: Voice; a note on the format mix (set in code); Talk breaks (prepare-ahead, hold dip); Normal links (the old talk-over/overlap sliders, now only for songs that start singing straight away); Drop-ins (dip mode + level); Writing (model).
- **Checked on the PC** with a JVM unit test (`ShowLogicTest`):
  - The format clock deals the exact mix every 10 songs.
  - `Lyrics.endingExcerpt`/`firstVocal` produce **exactly the PC's output on all 33 cached songs**. This caught a rounding difference: Java rounds ties up, while Python rounds them to even (LRC times like 12.25), so Kotlin now formats the Python way.
  - `fitDropIn` matches `fit_drop_in`.
  - Live calls: LRCLIB found Rebel Yell (vocals at 23.9 s, and the second lookup came from the cache). Claude's structured drop-in pick parsed fine (the "more, more, more" chant, RJ in at 3:58, 8.8 s to plan). A hit-the-post talk break came out at 107 words for a ~34 s target.
- **To do on the phone:** install, then a test-mode run. Watch voicing times for long talk breaks, the drop-in dip depth (try both modes), whether idents land as the song ends, and whether talk breaks hit the post as they do on the PC.
- 🐛 **First phone run: "Tubthumping" got "no timed lyrics" in 2.5s (and cached it).** Cause: **Android's `org.json` returns the string `"null"` from `optString()` for a JSON `null`**; desktop `org.json`, used by the JVM unit tests, returns `""`. LRCLIB's exact lookup for that version returns `"syncedLyrics": null`, so the phone took the four letters "null" as lyrics, parsed no lines, skipped the search fallback and **cached a "not found"**. Fix: `Lyrics.syncedLyrics()` checks `isNull()` explicitly (exact lookup and search). Same guard (`JSONObject.str()`) applied to the Spotify device id (null for some devices, which would break the no-active-device recovery), queue ids and the account name. The bad cache entry was removed from the phone with `adb shell run-as com.example.spotifyrj` (debug build). Lesson: JVM tests with desktop org.json can't catch Android org.json quirks.

### 2026-10-14/15: First phone run of the format clock
- **Run (old APK, before the lyrics fix; phone model: Haiku 5.5):** all four kinds worked with no crashes. Drop-ins 2, talk breaks 5, station IDs 3, straight 3. When the network behaved, start timing was exact (talk breaks 7.2/7.3s, 3.2/3.2, 1.9/2.0; idents 3.4/3.5 twice). It **hit the post twice** (Blitzkrieg Bop → We Will Rock You, Dancefloor → Don't Stop Believin'). Talk breaks took 44–57s to prepare, inside the 120s lead. Idents were voiced once in 86s, then cached.
- **Haiku writes short:** talk breaks came in at 60–75% of the requested length (18s for a ~34s target into Rebel Yell, 20s for ~35s into Livin' On A Prayer, so he finished 6–7s before the vocals). Drop-ins ran 3.5–4.4s (Opus on the PC: 7–12s). Lines were more generic, with a factual slip ("a guy working two jobs"). The user will try **Sonnet 5.5** on the phone. Ideas kept for later: count words before voicing and retry once if far short; when a talk break is shorter than the next song's intro, start it partway into that intro so it still lands on the vocals.
- 🐛 **Slow network made an ident 7s late:** the last-moment "where is the song now?" check took ~8s on the flaky Wi-Fi. Fix (phone): the main loop records when each reading was true (`readAtMs`). `goOnAir` and `dropIn` use a fresh reading only if it comes back within **1.5s** (`quickPlayback`, which abandons slow requests in a background scope), and otherwise time from the last reading plus the phone's clock. The PC doesn't do this last-moment check.
- **Dynamic dip (user idea):** dip less in quiet passages, where the music almost disappears under the RJ, and more in loud ones. Confirmed Spotify's `audio-analysis`/`audio-features` are still **403** for this app, so loudness has to come from elsewhere (see options).
- **Plan for the dynamic dip (agreed, to build next session):** measure the real output loudness rather than ask Claude. **Phone:** Android `Visualizer` on the global output mix (session 0, `MEASUREMENT_MODE_PEAK_RMS`); needs the RECORD_AUDIO permission, though nothing is recorded. Spotify blocks playback capture, and the mic doesn't work with headphones/Bluetooth. Xiaomi or Bluetooth may restrict it, so first ship a **live loudness meter** on the main screen to check readings track the music, then wire it in (switchable, falling back to the fixed dip). **PC:** WASAPI loopback measurement in `phase4.py`. Measure the ~2s just **before** the RJ starts (so his voice isn't counted).
  - **User's rule for the mapping:** **loud passages → keep the current dip level** (it's fine as is). **Quieter passages → dip much less, or not at all**, depending on how quiet. So the dip scales from the current level at loud down to no dip at quiet; thresholds to be calibrated from the meter readings.

### 2026-10-16: Loudness meter on the phone, calibrated
- **`LevelMeter.kt`:** Android `Visualizer` on the global output mix (session 0), `MEASUREMENT_MODE_PEAK_RMS`, sampled every 100 ms, with an energy average over the last 2 s. Needs RECORD_AUDIO, which the user grants from an "Enable loudness meter" button on the main screen; nothing is recorded. The main screen shows a live meter (bar = 2 s average). There's a once-a-second calibration log (logcat tag `SpotifyRJLevel`, with song and position), and every RJ moment logs "music level before the RJ".
- **It works with Bluetooth headphones (A2DP) on the Redmi**, and readings follow the music. The instant value jumps with beats; the 2 s average is what's used.
- **Calibration run** (driven from the PC: Spotify seeks plus `adb shell input keyevent` for volume):
  - **Readings don't depend on the phone volume** (−3 steps: −37.1 dB vs about −36 to −38 at normal), so the meter sees the mix before the Bluetooth volume is applied, and one set of thresholds works at any volume.
  - Levels: full dance chorus **−31**, loud rock chorus (Teen Spirit) **−34**, pop hook **−35**, quiet verses (Teen Spirit, November Rain) **−37.5 to −38**, dance breakdown **−39/−40**, soft piano intro (November Rain 0:20) and a song winding down **−43 dB**.
  - Verse vs chorus is only 3–4 dB (compressed masters plus Spotify's loudness normalisation). The big step is to the genuinely soft passages.
- **Thresholds:** `LOUD_DB = −36` (at or above: the usual dip), `QUIET_DB = −42` (at or below: no dip), scaled in between (Android dip: on from about −39; Spotify-volume mode: smooth). So choruses and hooks keep the current dip, quiet verses still dip, and soft intros and fade-outs get none, which matches the user's rule. **Drop-ins only** for now; talk breaks and idents log the level but keep the usual dip, since song B starts under the RJ.
- Model note: on Opus the phone's drop-ins ran ~9–10s and talk breaks ~11s for a short intro; earlier short lines were Haiku.
- **Verified the dip decision at chosen spots** with a debug-only test hook (`adb shell am broadcast -a com.example.spotifyrj.TEST_DROPIN` makes the running show say a cached station ident immediately, with loudness-aware dips forced on). Driven from the PC: November Rain 0:10 soft piano intro measured **−44.2 dB → "quiet: no dip"** ✅; Smells Like Teen Spirit 1:18 chorus measured **−34.5 dB → "loud: usual dip"** ✅.
- **Cleanup (user):** removed the diagnostics from the main screen: the live loudness meter display, the once-a-second calibration log, and the **Test mode** switch. The jump logic stays in `OnAir.kt` (flag `RJ.jumpMode`, now always off), and the debug-only test-drop-in broadcast stays. The meter still runs in the background for loudness-aware dips. Its **microphone permission is now asked for in Settings → Drop-ins** when "Loudness-aware dips" is switched on (the meter starts once granted; the service also starts it at show start). The **on-air log is hidden by default** behind a "Show on-air log" switch (with Clear).

### 2026-10-16: A second RJ, a late-night pop host (voice chosen)
- **Brief (user):** a female host for **late-night pop hits**, *inspired by* DJ Cara from GTA V's Non-Stop-Pop FM: charming, bubbly, funny and flirty, with **mild, radio-safe adult humour**. Michael (RJ Nova) gets a slightly cheeky side too. It's an original character: no copying the real voice actor's voice and no using her name. Persona testing happens on the PC first.
- **Voice audition:** `voice_audition.py` now supports several hosts (`--set rock|pop|pop_high`). The pop set covers the 4 British and 6 American female Kokoro voices plus two blends at 1.1×; `pop_high` covers 10 of them at pitch +8% and +14% (1.12×), later adding Bella at +10% and +12%. (DJ Cara's own voice is British, slightly husky and lower; her bubbliness is mostly attitude.)
- ✅ **Chosen voice: `af_bella`, pitch 1.08 (+8%), speed 1.12.**
- Next: her name (not "Cara"), whether she gets her own station, her persona prompt (bubbly/flirty/funny with mild adult humour), a cheekier Michael, and how two hosts fit into the code (per-host persona, voice and station).
- **Name and station (user):** **Roxy** on **Neon 101.5 FM** ("one-oh-one point five"). Taglines: "After-hours pop." / "The night's still young, babe." / "Pop for the after party." Six idents in her voice (e.g. "Stay right there, gorgeous. This is Neon, one-oh-one point five."). Hosts are picked per show (`--host rock|pop`, or `RJ_HOST`); automatic switching is maybe later.
- **Multi-host code (PC):**
  - **`rj/hosts.py`:** `Host` (rj_name, voice blend/speed/pitch, station) and `Station` (name, frequency, spoken frequency, format, taglines, idents). Rock = RJ Nova / Midnight Amp (voice from `.env`); pop = Roxy / Neon.
  - `rj/station.py` keeps only the shared rates and the format mix.
  - `rj/prompts.py`: `persona(host)` = `PERSONA_IDENTITY` + **`PERSONALITIES[host]`** + `SHARED_RULES`. Rock gained "a little cheeky now and then … radio-safe". Pop: bubbly, warm, flirty, best friend on a night out, "babe/gorgeous/darling now and then", pop-culture gossip, cheeky grown-up humour (innuendo, dating, exes, situationships, hangovers, 2 a.m. decisions), no swearing, nothing explicit.
  - `RJWriter(host)`; `--host` on `phase2/3/4.py` and `plan_dropins.py`.
  - New **`preview_persona.py --host pop|rock [--no-voice]`** writes and voices 6 links for a fixed song run (samples/persona/).
- **First previews:**
  - Roxy is flirty, playful and radio-safe ("whoever you were cuddled up with under there, you're going to have to let go of their hand now, babe"), with lines of 16.5–19.5s. **Issue: an endearment in all 6 lines**, despite "now and then".
  - Michael is subtly cheeky ("If you're still up and still looking good, that's either confidence or bad lighting, and I won't ask which.").
- **First live Roxy run (`phase4.py --jump --host pop`):** the shared show works for her. Talk breaks hit the post (Wake Me Up 7.9s, Feel It Still 10.9s), drop-ins found the pop hooks (We Found Love, Titanium, Love Me Again), and her idents played. Fun lines ("…I am titanium, darling, completely unbreakable. Unless someone leaves me on read. Then I'm basically wet tissue paper."). Issues: **pet names in all 8 lines**; one drop-in's Spotify volume dip failed with a transient 404 "No active device" (later ones were fine).
- **Pet names managed in code:** `Host.pet_name_every` (pop: 2). The writer adds `PET_NAME_OK` ("you may … once this time") or `PET_NAME_NONE` per line, like station IDs, and the pop personality now defers to those instructions. Preview: pet names on lines 1, 3 and 5 only.
- **Voice change (user):** Bella +8% didn't carry well over songs. **Roxy is now `bf_isabella` at +4% pitch, 1.12×** (also rendered Isabella +2% and +6% in samples/pop_high/ to compare).
- **Roxy's voice speed:** 1.12 → **1.08** (felt rushed). Timing isn't affected: talk breaks and drop-ins are scheduled from each voiced line's real length.
- **Per-host voice and model settings live in `.env` (user):** `RJ_HOST` (default host), `RJ_MODEL` (all hosts) with an optional `RJ_ROCK_MODEL` / `RJ_POP_MODEL` override, and `RJ_ROCK_VOICE[_SPEED|_PITCH]` / `RJ_POP_VOICE[_SPEED|_PITCH]`. These replace the old `RJ_VOICE*`. `hosts.py` reads them (its values are only defaults); `Host.model` feeds `RJWriter`. The Android build reads `RJ_ROCK_VOICE_SPEED` for Michael's default speed.
- **Rock host renamed: "RJ Nova" → "RJ Mike" (user).** "Michael" was always the Kokoro voice name (`am_michael`); the character name had never actually been said on air. His sixth ident now names him like Roxy's: "It's Mike, and you're on Midnight Amp, ninety-eight point eight, keeping the night loud, one song at a time." Changed on the PC (`hosts.py`) and Android (`Prompts.kt`, `Station.kt`, notification title, Test voice line). The phone re-voices the changed ident once (its cache is keyed by text).
- **PC moved to Sonnet 5.5 (user):** `RJ_MODEL=claude-sonnet-5-5` in `.env` (both hosts; `RJ_ROCK_MODEL` / `RJ_POP_MODEL` can still override). Test results: rock link written in 3.5s and pop link in 2.4s, both good. A pop drop-in plan took 3.7s, but its line ended with a stray JSON brace ("…Get up again, gorgeous.}"). Fix: `_clean()` now also strips stray `{}[]` from the ends of a line, as well as quote marks. The same fix is in Android `RJWriter.clean()`.
- **Android settings save only on Save (user):** the Settings screen used to save every change straight away, so a slider nudged by accident went live. Now the screen edits a draft copy of the settings (`RJSettings.draft()`, a separate prefs file). The top-right button reads **Save** and applies the draft with `copyFrom`; Back discards it. Reset to defaults also only takes effect when you save. Test voice uses the draft's speed and boost, so you can hear a change before saving it.
- **Fewer pet names for Roxy (user):** a pet name is now allowed on 1 line in 6 (`pet_name_every` 2 → 6), and only if it really adds something. Her personality says her charm is in what she says, not in pet names. Pet names are gone from her tagline ("The night's still young.") and ident ("Stay right there."). In a 6-line preview she used none, even on the line that allowed one.
- **Roxy on the phone:** new `Hosts.kt` (`Host`, `StationInfo`, `Hosts.ROCK` / `Hosts.POP`); `Station.kt` now holds only the shared rates. The phone checks its `voices.bin` against the PC's voices: Michael = speaker 16, **Isabella = speaker 22** (exact match). `Prompts.persona(host)` mirrors the PC version (identity + per-host personality + shared rules; Mike also gets his cheeky line now), along with `stationIdPlain(station)` and `PET_NAME_OK/NONE`. `RJWriter.startShow(host)` resets the RJ's memory when the host changes. `RJVoice.synth(text, host, speed)` uses the host's speaker and pitch: as on the PC, Kokoro speaks at speed/pitch and the result is resampled to raise the pitch (Roxy +4%). The ident cache key now includes speaker, pitch and speed, so Mike's idents are re-voiced once.
- **Settings:** a Host picker (RJ Mike / Roxy) takes effect at the next show start. Each host keeps their own voice speed (`voice_speed_<host>`, defaulting to `RJ_ROCK_VOICE_SPEED` / `RJ_POP_VOICE_SPEED` from `.env`; Mike's old `voice_speed` carries over), and Test voice uses the selected host. New BuildConfig fields: `RJ_HOST` and `RJ_ROCK/POP_VOICE_SPEED/PITCH`. The notification shows the host ("Roxy is on air").
- **Station jingles (`jingle.py`):** two ~10s rock stings for Midnight Amp, built from scratch with numpy (no samples, no music model):
  - **Guitars:** Karplus-Strong plucked strings. A burst of noise circulates in a delay line one period long and is softened on each pass, so it rings like a string. Stacked into power chords, distorted with tanh, filtered like an amp cabinet, and double-tracked left and right.
  - **Drums:** a kick (a sine sweeping down in pitch), a snare (filtered noise plus a tone), and a crash.
  - **Reverb:** convolution with a burst of decaying noise.
  - **Voice:** Mike's, 8% deeper and slower than on air, bass-boosted, compressed and almost dry, with a short delay on the frequency. The band dips under it.
  - **The two jingles:** *slam* (riff ×2, "This is Midnight Amp", snare fill, big hit, "Ninety-eight point eight FM", ending riff) and *chug* (palm-muted build-up, "You're on Midnight Amp", lift, "Ninety-eight point eight FM. Loud after dark.", ending riff).
  - **Fixes during tuning:** I checked tuning by numbers (all harmonics are clean multiples of the notes) and removed a DC offset from the pluck. After the user listened, the announcer got louder (+3.5 dB, deeper band dip), bassier (+6 dB below 200 Hz) and less echoey (2 repeats instead of 4, less reverb and doubling). Both were then lengthened to about 10s and given a couple more words.
- **Jingles on air:**
  - **Files:** `python jingle.py --use` writes them to `audio/jingles/<station>_*.wav`. The PC show reads that folder, and the phone app packs it as assets (gradle `assets.srcDir("../../audio")`).
  - **Rate:** one station ID in `JINGLE_EVERY = 3` is a jingle (alternating chug and slam); later changed to **1 in 2** (user). Spoken idents keep their own count, so all six still rotate.
  - **Timing:** a jingle is music, so unlike a spoken ident it doesn't play over the song. It starts 1.5s before song A ends, song A pauses at its end, and song B comes in 1s before the jingle ends, under its ring-out.
  - **Levels:** on the PC, jingles play at ×0.65 (they're mastered about 6 dB above a spoken ident). On the phone they get no LoudnessEnhancer boost (the voice does).
  - **Phone playback:** reads 16-bit WAV files from the assets, and the player now handles stereo (`channels`).
  - Neon has no jingles yet, so Roxy only does spoken idents.
- **First Roxy listening session on the phone (Sonnet 5.5):**
  - **What went right:** talk breaks landed on time (hitting the post and normal links), and idents used the new pet-name-free tagline and line. No pet names in about 9 lines. Lines were funny and on-song ("Five artists on one track and somehow everybody got a turn, that's what I call good manners").
  - **Bug: junk on drop-in lines.** All 3 drop-ins ended with junk: `</br>` or `}</br>`. It only happens on the structured (JSON) drop-in output, never on talk breaks. Fix: `clean()` / `_clean()` now remove anything tag-like (`</?[A-Za-z][^>]*>`), collapse spaces, then trim quotes, braces and brackets (PC and phone). Patched on the phone.
  - **Drop-in overrun, left as is (user):** one drop-in line ran 3.6s past its moment ("Need to Know": about 29 words where only ~5.4s, roughly 19 words, fit after the settle-in pause).
    - **Not a pace problem:** I measured the voices at speed 1.0: Michael 2.79 and Isabella 3.30 words/s. At the speeds in use, Mike speaks about 3.35 and Roxy about 3.56 words/s, so Roxy is the faster talker, and per-host pace in the prompt wouldn't help.
    - **Cause:** Sonnet ignoring "never longer than the moment" on a very short moment. It happened on 1 of about 39 logged drop-ins (none in about 36 earlier ones on Opus).
    - **Options considered but not taken (judged too harsh or unnecessary):** a word budget, skipping a drop-in when it overruns, a shorter settle-in pause for long lines, and Opus just for drop-ins.
- **Neon jingles (Roxy):** four synthesized pop jingles, two on air:
  - **On air:** *zap* and *bounce*, at the same rate as Midnight Amp's (1 in 2 station IDs).
    - **zap:** quirky and funky. 124 BPM octave-jumping synth bass, syncopated kick, claps, cowbell, offbeat supersaw stabs, a laser zap, a one-word "Neon!" hook, a stutter ("o-o-one-oh-one point five FM!") and a tape-stop ending.
    - **bounce:** 118 BPM supersaw pads (Am–F–C–G), sub bass, arpeggio and four-on-the-floor drums with the name and frequency, then a drumless breakdown for the tagline, a riser and a final stab.
  - **Not picked:** *drop* and *funk*. `ON_AIR` in `jingle.py` records the picks, and `--use` writes only those.
  - **Style:** inspired by the feel of GTA V's Non-Stop-Pop jingle that the user shared (quirky and beaty), but original: no melody or hook copied.
  - **Feedback during tuning:** the chopped, pitched "Ne… Ne… Neon!" vocal hook sounded odd in a TTS voice, so it became a single natural "Neon!".
  - **Roxy's imaging voice:** speed ×0.95, pitch ×0.98, light low end (+0.4 below 260 Hz). Mike's stays ×0.92 / ×0.92 with +6 dB below 220 Hz.
  - **Balance:** by measurement, voice-over-music level matched to Mike's approved jingles (about 10–12 dB). Pop pads got ×1.5 and the funk groove ×2.2.
- **Roxy's persona, deepened (user):**
  - **Source:** the user shared a list of DJ Cara's GTA V Non-Stop-Pop lines as the target feel. We borrowed her *comedic techniques*, written in our own words, with no lines copied and no real person named or imitated.
  - **New traits:** bossy orders to the listener (now and then, sometimes softened with "please?"), overdramatic-then-undercut (threatens to cry, admits she's fine), satire of modern life (selfies, influencers, wellness fads, juice cleanses, dating apps, therapy-speak, the too-cool-for-pop crowd), pop's loudest defender ("no guilty pleasures, only people pretending"), rants that tumble then snap back to the music, and silly self-descriptions when she says her name. She keeps her warmth and flirty side. Radio-safe: no swearing and no drug jokes (the source has both).
  - **Drop-in topics per host (PC + phone):** pop gets a bossy order, a dig at modern life, defending the song against snobs, an overdramatic plea not to change the station, the tease, and "whatever feels natural". Rock keeps its list.
  - **Tuning by preview:**
    - The first preview had "please" in 6 of 6 lines; after making orders occasional, 1 of 6.
    - Then "honestly" showed up in 4 of 6; after adding a no-verbal-tics rule, 1 of 6.
    - Sample: "Roxy, your slightly overcaffeinated host, will be over here pretending she can do that bassline with her hips."
- **Mike's persona, deepened (user):**
  - **Source:** the user shared Kenny Loggins' GTA V Los Santos Rock Radio lines as the target feel. We borrowed the techniques in our own words, with no lines copied and no real person named or imitated.
  - **New traits:** a mellow, soulful late-night rock veteran and self-appointed sage who talks to the listener intimately. His signature is sincere-sounding life wisdom that swerves into a dry, cynical punchline (love, fame, money, marriage, the music business), delivered straight. He's romantic about the open road and the golden age of rock (convertibles, wind in your hair, big solos, sailing into the sunset) and mildly suspicious of phones, streaming and plastic modern life. Now and then his advice escalates step by step into something absurd. Kept: observational humour and the radio-safe cheekiness (no swearing; the source's darker or explicit bits left out).
  - **Rock drop-in topics:** era riff, mellow wisdom with a dry punchline, the tease, the open road and the night, a gentle grumble about modern life, and "whatever feels natural".
  - **Tuning by preview:** the release year turned up in 5 of 6 links, so a rule now says mention it only when it adds something (0 of 6 after).
  - **Samples:** "indecision is just freedom wearing a heavy coat, which sounds wise until you realize it's also how I ended up with three gym memberships"; "the best relationship advice ever given came from a man who never once followed it, and he was me".
- **Occasional swearing (user: "like the GTA versions, just don't overdo it"):**
  - **Rationed in code, like pet names:** `SWEAR_EVERY = 5` (station.py / Station.kt). One line in 5 gets `SWEAR_OK` ("one swear word if it lands naturally: damn, hell, bloody, arse, bastard, bollocks, wanker…; no f-word, no slurs, nothing aimed at the listener; skipping is fine"). Every other line gets `SWEAR_NONE`. The allowed slot is offset from the pet-name slot.
  - **Personalities:** both now say an occasional swear word is fine when the break's instructions allow it.
  - **Preview:** Roxy used it once ("bloody well dance") and Mike passed on his slot. No other swearing.
  - **Separate slip in the same preview:** Mike said "Mick Strummer". He meant Mick Jones; Joe Strummer is the other frontman. It's an occasional Sonnet fact error.
- **Loudness-aware dip, recalibrated (user: "it should have dipped a bit"):**
  - **What happened:** in the second Roxy session, drop-ins over choruses and hooks measured -41 to -46 dB, below the old QUIET_DB (-42), so 3 of 4 got no dip.
  - **Constraint:** Android's dip (the phone's mode) has a single fixed depth, so partial dips are impossible there.
  - **Fix:** LOUD_DB -36 → **-42** and QUIET_DB -42 → **-50**. In Android mode, anything above near-silence now gets the dip. Only fade-outs and soft intros (≤ -50 dB) go undipped. Spotify-volume mode still scales proportionally in between.
- **First live jingle (neon_bounce):** it started 1.4s before the song's end, song A paused at its end, song B came in 0.7s before the jingle finished (Spotify took 1.4s to respond), and the dip was released at the end. First drop-in after the tag fix came through clean.
- **Small known issue:** time checks in talk breaks can be ~3 min stale ("8:24" said at 8:27), because phone talk breaks are written ~2 min ahead.
- **Lighter voice model (user: the phone gets laggy with a third app open):**
  - **PC experiment (`tts_lightweight.py`):** the same lines in fp32 / fp16 / int8 Kokoro, 2 threads like the phone, each in a fresh process.

    | Model | File | Speed | Peak RAM (2 voices loaded) | Tone shift vs fp32 | Added hiss |
    |---|---|---|---|---|---|
    | fp32 | 310 MB | 1.2× | 1,070 MB | (reference) | (reference) |
    | fp16 | 169 MB | 1.2× | 885 MB | 0.6–1.2 dB | none |
    | int8 | 88 MB | 1.0× | 807 MB | 1.2–1.4 dB | none |

    - **Measurement fix:** a frame-by-frame spectral comparison was meaningless, because each model's pacing differs by ±2% and the frames drift apart. Replaced it with timing-independent measures: the average spectrum ("tone") and energy above 8 kHz ("hiss").
    - **Result:** int8 is slightly *slower* on the PC's x86 CPU (common), but ARM phones usually run int8 well. The user listened and found int8 "almost as good as fp32".
  - **Phone:** sherpa-onnx's `kokoro-int8-multi-lang-v1_0` (`model.int8.onnx`, 114 MB). Its `voices.bin` and `tokens.txt` are byte-identical to the current model's, so speaker numbers are unchanged. Pushed next to `model.onnx` (nothing replaced).
    - **New setting:** "Lighter voice model" (on by default). RJVoice loads `model.int8.onnx` when the setting is on and the file exists, and reloads if the setting changes (freeing the old model first).
    - **Logging:** every clip now logs "voiced Xs in Ys (Z× real time, model)", to measure the speedup against fp32's ~2.2×.
- **int8 on the phone: slower, switched off (user):**
  - **Live readings:** 9.0s took 23.8s (2.6×), 24.2s took 100.1s (4.1×) and 7.0s took 23.6s (3.4×), against about 2.2× for fp32. The phone's CPU apparently lacks fast int8 instructions.
  - **Cost:** a talk break wasn't ready before the song ended, so it was dropped (the song went straight into the next).
  - **Decision:** the user turned "Lighter voice model" off. fp32 stays, `model.int8.onnx` stays on the phone, and the setting is kept for later experiments.
  - **Lesson:** quantization saves memory, but it only saves time if the chip has fast int8 maths (ARM dot-product / i8mm). Measure on the real device.
  - **Push gotcha:** the first `adb push` silently went nowhere, because Git Bash rewrote `/sdcard/...` into a Windows path. Always use `MSYS_NO_PATHCONV=1`.
- **Seen in the same session:**
  - **New Sonnet drop-in leak:** "...songs like this.moment_start_seconds_placeholder". `clean()` now also removes words containing underscores (PC + phone). Built, not yet installed.
  - **Mike's first live jingle (chug):** handover fine. The app's safety "play" afterwards got a harmless 403 "Restriction violated", because the song was already playing (Spotify's state lagged).
- **Cloud / Play Store discussion:**
  - **Spotify is the blocker for a public app:** development mode caps an app at 25 users, extended access is now for organisations, and the developer policy (as I recall it) forbids overlapping or mixing Spotify audio with other audio. Spotify ships its own "DJ" instead.
  - **For personal use:** cloud TTS isn't needed. If phone lag gets worse, options are low-priority voicing threads, or the PC as the voice server.
- **Time checks fixed (stale and too exact):**
  - **Problem:** phone talk breaks are written ~2 min ahead, so "8:24" was said at 8:27.
  - **Air time:** the writer now gets `on_air_in_s` (talk breaks: song end − now − the planned talk-over; drop-ins: the middle of the allowed window − current progress) and builds the time instruction for the moment the line airs.
  - **Rounding in code:** Claude's own rounding was wrong ("gone half five" at 5:23), so `spoken_time()` / `spokenTime()` (PC + phone) rounds to the nearest quarter with radio wording: "coming up to half past five", "just gone eleven", "quarter to nine", "midnight". The prompt says to use that wording and never be more exact.
  - **Check:** preview at 17:25 gave "It's coming up on half past five on a Saturday". Installed on the phone.
- **Experiment: an LLM "program director" picks each handover (`simulate_director.py`, dry run on the 20-song Midnight Amp test playlist, Sonnet, low effort, ~2s per decision):**
  - **Inputs:** both songs, the current song's ending lyrics (`ending_excerpt`), the next song's intro length (`first_vocal`) and the last 6 decisions. It has its own system prompt (`DIRECTOR_SYSTEM`), not the host persona, and answers JSON {choice, reason}.
  - **Free choice:** good judgement (talk breaks on long intros like Rebel Yell 24s and Baba O'Riley 65s, drop-ins on chants like "Hey ho, let's go"), but it talked on **18 of 19** handovers (0 straight, 1 station ID, 58% talk breaks) despite "talk on roughly half". It also ran 3 in a row and one reason contradicted its choice.
  - **Hybrid (`--bag`):** the format clock's round of 10 sets the mix, and the director only picks *which* song gets *what* (the choice enum is limited to what's left in the round). Mix: 16% / 21% / 32% / 32% against the clock's 20 / 20 / 30 / 30, longest run 2. Placements are sensible: drop-ins on chants, talk breaks on long intros, station IDs at era jumps, straight where songs flow ("November Rain → Nothing Compares 2 U").
    - **Weakness:** at the end of a round it's forced ("only straight and station ID remain"), so Baba O'Riley → November Rain (74s intro) got a station ID in place of a talk break.
- **Program director mode (PC `--director` / `RJ_DIRECTOR=1`; phone Settings toggle "Program director", off by default):**
  - **Where:** `rj/director.py` and `Director.kt`. At each song start, Claude decides what the song's ending gets.
  - **Inputs:** current-song ending lyrics, the next song's intro, the last 6 decisions, and the next 4 handovers from Spotify's queue (cached lyrics only; the cache for those is warmed in the background).
  - **Mix:** the format clock's round of 10 still sets it (`FormatClock.remaining()` / `take()`); the director only places the moments.
  - **Feasibility filter (in code, before Claude):**
    - **Talk break:** only if the song has at least `min_talk_break_s` left (PC 45s, phone 100s, since the phone voices slowly).
    - **Drop-in:** only with timed lyrics and at least `min_drop_in_s` (PC 25s, phone 45s) before the end of its window.
    - **If nothing left in the round fits,** it borrows from the next round.
  - **Shortcuts and fallback:** a single option skips the Claude call. Failure or a slow call (>20s) falls back to `clock.next()`. On the phone, the decision runs in the background and the moments wait for it.
  - **Live-queue findings:**
    - Spotify's queue endpoint returns 20 tracks; the next 2–3 are reliable.
    - Hybrid + 4-ahead on the user's pop queue: exactly 20/20/30/30, sensible placements. One planning slip: it spent its last talk break on an 8s intro while seeing Clocks' 30s intro coming.
  - **Dry test on the PC:** with 58s left in "Timber", it chose a station ID ("party energy gives way to Riptide's mellow ukulele"). With 30s left, only straight / station ID were offered.
  - **Rationale for the filter (user's point):** back-to-back moments are fine (each is prepared during its own song); the real risk is short songs and long talk breaks on the phone.
- **News & updates segment, PC dry run (`rj/news.py`, `simulate_news.py`):**
  - **User's choices:** no traffic. Weather for a city setting (`RJ_WEATHER_CITY`, default "Beverly Hills, California"). Crime and lawsuit news is fine if it's about music or celebrities. Everything in the host's own words; attribution doesn't matter ("a fun RJ app for myself").
  - **Sources:**
    - **RSS feeds per station (free):** rock = Ultimate Classic Rock, Loudwire, Rolling Stone, Consequence; pop = Billboard, E! News, Rolling Stone, NME. Items are filtered to the last 7 days.
    - **Weather:** Open-Meteo geocoding + forecast (free, no key).
    - **Artist news:** Claude's web search about the queue's artists ($10 / 1,000 searches).
  - **Web search lessons:**
    - The dynamic-filtering tool (`web_search_20260209`) at low effort returned nothing or tag pages, because Claude can't see the results' `page_age`, so it refused undated stories.
    - Fix: code dates each story from the result's `page_age` ("9 days ago"), matched by URL, and drops anything older than 14 days. Claude no longer judges dates.
    - The basic tool (`web_search_20250305`) at medium effort did better: 7s and 3 searches vs 25s and 4, and found the real stories (Dua Lipa vs Samsung lawsuit, dated today; old ones dropped by code).
  - **Writer:** host persona + `NEWS_GUIDE` (only facts from the items, never from memory; 1–3 items; alleged stays alleged; deaths respectful; skip politics and religion; 10–60s), JSON output {items, seconds_estimate, script}.
  - **Checks:** a manual fact check found every detail in the sources. An early run credited Rolling Stone for a Billboard item, and a political Nicki Minaj story slipped in; both rules were tightened. Credits were then made optional (user).
  - **Samples:** segments of 30–51s voiced in `samples/news/`. Roxy (weather): "Beverly Hills is overcast and a toasty twenty-six degrees, so the sun's hiding but your outfit doesn't have to". Mike: Iron Maiden scrapping their 2027 hiatus, "retirement is just a rumor with a good publicist".
- **News bulletins on the PC show (phase 2):**
  - **Bulletin jingles (`jingle.py --news`), with parody names from the user:** "Backstage Bulletin" (Mike) and "Neon News" (Roxy).
    - **First attempt:** too much like the station jingles. The user wanted real news-bulletin sound.
    - **Rebuilt with new synthesized instruments:** staccato strings, synth brass that opens up as it swells, timpani with a settling pitch, Morse beeps, a two-tone news chime, and a reversed-cymbal swell.
    - **The pieces:** intro (Morse → 1 bar of 16th-note string pulse over i–VI–V with timpani and brass → cymbal swell into a brass + timpani hit → the name, 5.5s), separator (rising two-tone chime over a timpani tap, 1.5s), outro (pulse → resolves to a major chord, 3.5s). Rock is in D minor and darker; pop is in E minor and brighter.
    - **Files:** stored in `audio/news/<station>_{intro,separator,outro}.wav`, kept apart from `audio/jingles/` so the station-ID rotation doesn't pick them up.
  - **Writer:** returns parts {opening, stories[], closing}. `news.assemble()` builds intro → opening → story → chime → story … → closing → outro (jingles at ×0.65, 0.25s breaths), and `news.build_segment()` does fetch → write → voice → assemble.
  - **`phase4.py`:**
    - **Rate:** a "news" moment about once every `NEWS_EVERY = 10` songs (only if at least 100s of the song is left at its start), overriding the clock or director for that song. It's prepared 90s before the end.
    - **Placement:** like a jingle: it starts 1.5s before song A ends, song A pauses, and song B comes in under the outro's ring-out. Weather is on every other bulletin; `--no-news` turns bulletins off.
  - **Skip (`phase3.skip_pressed`, Windows `msvcrt`):** press **S** in the console during any RJ moment to stop the voice and go straight to the next song.
  - **Assembled samples (`samples/news/*_bulletin_*.wav`):** Mike 56–67s (Iron Maiden, a respectful Glenn Hughes heart-surgery story, Grohl and Smear with the Pretty Reckless); Roxy 61–75s. One Roxy bulletin went all-David Guetta from the artist search, at 204 words, just over the 200-word limit.
- **Story picking (user):**
  - Political news is allowed.
  - At most **one** story about the **next song's artist**, found by web search about that one artist only; the rest is general news from the station's feeds.
  - Repeats across bulletins are fine (slow news days), so there's no memory of used stories.
  - Claude (as the host) picks 1–3 stories from the feed items (newest 8 per feed, last 7 days) plus any next-artist story (dated in code, last 14 days).
- **News bulletins on the phone (port of phase 2):**
  - **`News.kt`:** RSS (XmlPullParser), Open-Meteo weather, next-artist web search via the Java SDK (`BetaWebSearchTool20250305`, results' `pageAge` → dates in code, `pause_turn` resumed), `RJWriter.writeNews` (parts) and assembly into one 44.1 kHz stereo clip. The voice is upsampled from 24 kHz. Jingles are scaled by 0.65 × 10^(−boost/20), because the clip plays with the voice's LoudnessEnhancer boost.
  - **Pieces:** `assets/news/` (from `audio/news/` via the shared assets srcDir).
  - **Scheduling:** about once every `Station.NEWS_EVERY = 10` songs.
    - **Prepared a full song ahead (user):** it starts during the song before, once that song's own talk break or drop-in is voiced, so the single voice engine isn't contended.
    - **At the next song change,** the bulletin takes that song's ending (`Moment.NEWS`), overriding the clock or director. It plays like a jingle: 1.5s before the end, song A pauses, song B comes in 1s before the outro ends. If it isn't ready, that song goes straight.
  - **Skip:** a "Skip" action in the RJ notification and a "Skip RJ" button on the main screen (`RJ.requestSkip()`, honoured within 10s). It stops any talk break, ident, jingle, bulletin or drop-in and goes on to the next song. `Playing.stop()` now ends the clip's clock too.
  - **Settings:** "News bulletins" on/off (default on) and "Weather city" (default "Beverly Hills, California").
  - **Debug:** `adb shell am broadcast -a com.example.spotifyrj.TEST_NEWS` makes the next song's ending a bulletin.
- **First phone bulletin test:**
  - **Preparation worked:** a 61s Neon News bulletin with 3 stories and Pune weather (the user's city setting) was prepared in 136s during the song before its slot.
  - **Lost to a restart:** the show was stopped and started before the bulletin aired, which dropped it. The user chose to keep it simple: no persistence across restarts, and no change to the debug trigger.
  - **Repeated joke:** Roxy's "I'll weep… I've got snacks" plea came back three times in a day, because the writer only showed her last 3 lines. Now `RECENT_LINES = 10` (PC + phone).
- **First phone bulletin on air (Neon News, 64s, 3 stories, Pune weather):**
  - **Bulletin:** prepared in 149s during the song before (right after that song's talk break was ready), and started on cue as song A ended.
  - **Bug:** after ~62s with song A paused, **Spotify dropped the phone as its active player** ("Device not found" 404). The usual wake-up (transfer playback, retry) failed too, so the next song never started, and the listener had to press play.
  - **Fix:** `onDevice` falls back to pressing the phone's own media key (`AudioManager.dispatchMediaKeyEvent`: NEXT, then PLAY). That reaches the local Spotify app directly, whatever Spotify's servers think. Station-ID jingles never hit this (their pause is only a few seconds).
- **Phone reinstalled (Nov 2):** the user had uninstalled the app, which also deleted its Kokoro model under `Android/data/…/files/kokoro/`. Re-downloaded `kokoro-multi-lang-v1_0` (350 MB) and pushed `model.onnx`, `voices.bin`, `tokens.txt`, `lexicon-us-en.txt` and `espeak-ng-data/`. MIUI blocked the first `adb install` ("Install canceled by user") until the on-phone "Install via USB" prompt was accepted.
- **Third host: Big Smoke on Lowrider 104.7 FM (West Coast hip hop, old school through today):**
  - **Name:** the user's pick, a GTA San Andreas homage, for personal use only.
  - **Voice audition (`voice_audition.py --set westcoast`):** 17 candidates. The user picked **am_adam at pitch 0.90 and speed 1.12** (the deeper take, then +15% faster). Kokoro has no ethnicity or accent controls, so the persona lives in the writing.
  - **Persona:** studied from GTA V's West Coast Classics (DJ Pooh) and Radio Los Santos (Big Boy) lines, in our own words. Music-nerd nuggets (year, album, producer, samples, sales), classics and OG respect while loving the new West Coast, crew talk ("y'all", "my man", "your boy Big Smoke"), plays on titles, lowrider and street culture, sly humour, "rest in peace" for artists who've passed.
  - **Boundaries:** the user wanted none. Drug jokes are allowed and swearing isn't rationed (`Host.swear_every = 0`, PC + phone). The N-word stays out (my call). Slang is written in normal spelling, because the TTS mangles phonetic spellings, and the facts-only rule is kept.
  - **Drop-in topics:** a music nugget, shout-outs to the lowriders, OGs and night shift, the tease, playing on the title, neighbourhood jokes, or whatever feels natural.
  - **Previews and a live PC test:** most trivia was right (Regulate samples "I Keep Forgettin'", Warren G is Dre's stepbrother, Westside Connection's line-up). There were 2 slips: "Gin and Juice" called the lead single, and "The Next Episode" said to close *2001*.
  - **Phone:** speaker **11** (am_adam, an exact vector match), BuildConfig `RJ_HIPHOP_VOICE_SPEED/PITCH`, the same personality text, host picker. No jingles or news for Lowrider yet (spoken idents only; `News.FEEDS` lookup made safe for stations without feeds).
- **Lowrider jingles, first samples (Nov 4):** four 12–13s G-funk station IDs in `jingle.py --host hiphop`, in C minor at 92 BPM with swung 16ths. There's a Rhodes (FM electric piano with tremolo), a sliding Moog-style bass, an 808, the high whining portamento lead, and vinyl crackle. Big Smoke's imaging voice is am_adam a touch slower and deeper than on air.
  - **cruise:** the whine answers "Lowrider", then the frequency, then the tagline; the lead dives away at the end.
  - **talkbox:** a vocoder makes a synth sing "Low-ri-der" (Kokoro's slowed voice as the mouth, a saw as the throat).
  - **hydraulics:** "Hit the switch!", two hydraulic hops, then the groove; the last chord tape-stops like the car dropping low.
  - **scratch:** needle drop, a baby scratch on "Lowrider", and a backspin ending.
  - **Balance:** the voice-over-music level was matched to Mike's approved slam jingle (+7.4 dB): 6.9–8.5 dB.

### 2026-11-10: A smarter program director: length and angle for every break (PC)
- **Goal (user):** the director should decide where to speak, what to say and for how long: witty one-liners, short
  or longer bits whenever they suit.
- **The brief:** `Director.decide()` now returns `{kind, length, angle, why}` instead of just the moment.
  - **Lengths** (`station.LENGTHS`): one-liner 3–6 s, short 7–12 s, standard 13–19 s, long 20–25 s. The user capped
    it at 25 s (first proposal went to 40 s). Each has its own guide in `prompts.LENGTH_GUIDES`; the old fixed
    "10–20 s" in the switchover guide and "5–10 s" in the drop-in guide are gone.
  - **Angle:** one short direction for the host (a fact, a joke on the title or era, a callback, a tease, the
    mood). It replaces the rotating drop-in topics when the director is on. The host gets it as a note, "a
    direction, not a script".
  - **The director now sees** the host's last 8 lines on air (to vary angles and set up callbacks), the day and
    part of day (it had invented "the 3am crowd" on a Tuesday afternoon), and which lengths are possible.
- **Code keeps it honest** (`format_clock.Lengths`): drop-ins are one-liner or short; one long break in
  `LONG_EVERY = 8` handovers; a length that isn't allowed comes down to the nearest one that is. Without the
  director, the clock path gets a weighted random length (`LENGTH_WEIGHTS`), so it varies too.
- **Hitting the post with a length:** `writer.post_total(length, intro)` sizes the break to cover the next song's
  intro plus ~4 s of the ending song, within the length's range. If the intro is longer than the break, he
  stops early and the intro plays on (`SWITCHOVER_INTRO_OUTLASTS`). `TALK_OVER_A_S` is gone.
- **`simulate_director.py` rebuilt** on the real `Director` (clock, feasibility, lengths), with `--lines` to write
  each break from its brief so the brief and the line can be read side by side. The old `--bag`/`--ahead` flags
  are gone (always on, as in the show).
- **Dry runs (Sonnet 5.5):** Mike, 14 handovers: 4 one-liners, 4 short, 1 long; longest run of one moment 2. Roxy,
  9 handovers: 3 one-liners, 2 short, 1 standard. Sample lines: "Two minutes and change, and nobody asked for a
  bridge" (over the Ramones' closing chant); "Three chords, two minutes, zero patience, and now Queen want your
  feet involved."
  - **Fixed after the runs:** Roxy's lines sometimes ended in a zero-width space (now stripped in `_clean`), and once
    repeated the director's wording (the note now says not to). The director is told that a short break over a
    long intro stops early.
- **Where he speaks is the AI's pick too (user: "the spots are still old").** The user chose two new kinds of spot
  (out of four offered; not chosen: two moments in one long song, and talking only over the next song's intro):
  - **Drop-ins anywhere in the song**, not just the last 100 s: `writer.drop_in_window()` runs from when it can be
    ready (`DIRECTOR_MIN_DROP_IN_S` after the decision, and at least 30 s in) to 15 s before the end. The guide now
    names mid-song spots (a groove after a chorus, a breakdown) and adds verses and the first big chorus to avoid.
  - **Talk-break entries**, picked by the director: `over_end` (as before), `outro` (in as the singing ends, over
    an instrumental outro of 6–30 s, `director.outro_tail()`; prepared that much earlier) or `cold` (song A plays
    out and pauses, he talks, song B comes in under his last words). `writer.outro_plan()` sizes an outro break
    to cover the outro + the next song's intro, bringing a length down if it's too long for that.
  - **The song's shape** for the director (`lyrics.shape()`): where the vocals start, stretches without vocals,
    where the singing ends and how much music follows. It also gets the whole song's timed lyrics from where a
    drop-in could start, not just the ending.
- **Dry run (Mike, 14 handovers):** drop-ins landed mid-song (Highway to Hell's second chorus at 1:46 of 3:28,
  Tubthumping at 2:43 of 4:38); one cold link, after Song 2's hard stop ("Two minutes flat and out the door").
  The outro entry was offered on 7 of the 20 songs but not picked (some of those outros are solos).
  - **Bugs found and fixed:** a drop-in came back "yes" with a moment past the window and the line "x" (now:
    lines under 3 words, or starts outside the window, are refused before voicing), and a line ended in `”,`
    (`_clean` now drops leftovers after the closing punctuation).
- **Live run (PC, Mike):** drop-in over Tubthumping's chant, then talk breaks into The Look and Sweet Child O'
  Mine (the director's angle said "don't repeat the leather or sneer jokes" and the host didn't), then a station
  ID "after three talk moments in a row". The show now also writes its output to `logs/show-<date>.log`.
- **One ahead (user's idea):** once this song's moment is ready, the next song's brief is decided and its drop-in
  or talk break written and voiced in the background (writing + TTS are the slow part, worst on the phone). It
  airs when that song comes on. Dropped if a different song comes on; a talk break prepared ahead is checked at
  the usual preparation time and rewritten if the song after it has changed. Its time check is written for when
  it'll air (the next song's position is passed as negative: it starts that far from now). Songs due a news
  bulletin aren't prepared ahead. Station IDs and straights need nothing ahead.
- **Fixed:** the log said "hits the post" when a break was shorter than the next song's intro (it now says it
  stops before the vocals).
- **Live `--jump` run with one ahead (19 songs, 15:41–15:57):** every drop-in and talk break after the first was
  prepared during the song before and ready within a second of its song starting; none dropped. The first live
  **cold link** (after November Rain: "Let that last piano chord settle…", then Nothing Compares 2 U came in
  fine) and the first **outro entry** (Love Is A Long Road, in 14.4 s before the end). Drop-ins mid-song too
  (The Clash at 1:09).
  - **Lengths:** 6 one-liners and 6 short, no standard or long: the director leans short.
  - **"Tuesday afternoon" became a tic** (in most angles and three lines running): giving the director the day
    overrode the host's "don't mention the day" rationing. Now it's background only for the director.
  - **Fixed:** the news bulletin missed its slot in `--jump` (jumped to 50 s before the end; it needs 90 s), so
    jump mode now lands earlier for news; Spotify sent "Joan Jett &amp; the Blackhearts" (now unescaped before
    it reaches Claude); log wording for straights/IDs ("nothing to prepare") and outro breaks that end before
    the song does.
  - **Noted:** once the host reused the director's wording ("a small-town girl, a city boy, and a midnight train").
- **After the run (user's calls):**
  - **Longer breaks sometimes:** after `SHORT_RUN_MAX = 3` one-liner/short talk breaks in a row, the next must be
    standard or long (`Lengths.short_run`, enforced in code; the director is told when it's due). The prompt now
    asks for about one talk break in three to be standard or long.
  - **Fewer station mentions:** `STATION_ID_EVERY` 3 → 5, and never in a one-liner. Dry run: 1 in 11 lines.
  - **Two moments in one song** (user: "it should not be restricted"): a song with a talk break or station ID can
    also get a drop-in earlier in it (`brief["extra"]`), prepared ahead like the rest, finishing at least
    `DROP_IN_BEFORE_BREAK_S = 45` before the end. Code only blocks what can't be delivered, plus no two such songs
    in a row. A talk break followed by a drop-in early in the next song was already possible.
    - First try: the director was offered it on every song and declined every time ("Don't overdo it" read as
      "don't"); aimed at "roughly one song in four or five", it took 3 of 12, e.g. a drop-in over Tubthumping's
      chant then a talk break into Rebel Yell, and a drop-in over Don't Stop Believin' then a 20 s cold link.
    - A bug caught by the dry run: the "two moments possible?" check read the options before they existed
      (`UnboundLocalError` on every song; the format clock took over each time, as designed).
  - **Still to look at:** Mike says "friend" a lot.
- **Live `--jump` run, pop playlist on Midnight Amp (21:41):** the prepared lines for the next song were dropped
  twice as "a different song came on", though it was the same song. **Spotify plays a different copy than its
  queue shows:** Glamorous came on with a different id, and the queue's "Scandalous - U.S. Radio Edit" played as
  "Scandalous - StarGate Radio Mix". The dropped line also stayed in the host's memory, so the director thought
  it had been said ("the host just talked about this exact handover").
  - **Fix:** `same_song()` in phase4: the same id, or the same title (ignoring " - Radio Edit"-style suffixes and
    brackets) and main artist and a length within 3 s (another mix has other timings: a drop-in would land in
    the wrong place). A dropped line is taken out of `writer.history`. Drops now log both ids.
- **Live `--jump` run, Roxy (21:45–22:00, 15 songs; started before the fixes below):**
  - **Worked:** the first live two-moment songs (Only Girl: a drop-in at 2:40 then an 18.6 s standard break;
    1 Thing; Let's Go All The Way), the news bulletin in jump mode (landed 100 s before the end, ready in 60 s with
    28 s to spare), outro entries, standard breaks, prepared-ahead lines on every song that matched.
  - **"West End Girls - 2001 Remaster" queued, the 2018 Remaster played** (different length): the prepared
    drop-in was rightly dropped, but the director re-decided and still remembered its first decision, so Roxy
    said "Two West End Girls in one night" (it played once). **Fix:** `match_song()` returns "same", "version"
    (same title and artist, other length: keep the decision, plan the drop-in / extra drop-in / outro entry
    again) or None (re-decide, and `Director.forget_last()` drops the old decision).
  - **A line ended in a NUL character** (it also broke the log monitor's grep): `_clean` strips control characters.
  - **`&amp;` in the director's angles** ("Hall &amp; Oates", "R&amp;B"), from the look-ahead list's raw Spotify
    names: unescaped there and in `_clean`.
  - **An extra drop-in suggested for a hook past its window** (Sly Fox's na-na-na at 3:35, window ending at 3:14;
    the planner fell back to a verse line): the director is now told the window ("between 1:10 and 3:14").
  - **Log label rewritten** (`talk_break_landing()`): from the real numbers, where the break ends (hits the post,
    stops N s before the vocals, finishes before the song ends, runs over the vocals).
- **Live `--jump` run on the fixed code, Roxy, same playlist (22:01–22:11, 10 songs + news):** clean.
  Glamorous and Scandalous (the mix swap, within 3 s) matched and their prepared lines aired; the West End Girls
  remaster swap kept the decision and re-timed the drop-in ("East end boys, West end girls, and somehow everyone
  ends up at the same bar by midnight"), no false "second" one; the bulletin made its slot again (ready in 53 s);
  the new log labels read right. No errors.
  - **Noticed:** two moments on 3 of 9 songs (a bit above the one-in-four-or-five aim); jokes come back across
    runs ("ten-minute club mix", the "ride" chant) because the host's memory of what he said lives only in one
    run; on the PC the weather is Beverly Hills (no `RJ_WEATHER_CITY` in `.env`; the phone uses Pune).
- **Next:** a live listen on the PC (`--jump` reaches outro entries early too), then port to the phone
  (`Director.kt`, `Prompts.kt`, `RJWriter.kt`, `OnAir.kt`, `Lyrics.kt`).
- **Web demo for recruiters (Nov 15–17):** a live version in the browser, since Spotify can't be used publicly.
  - **How it works:** 10 MP3s from the user's own collection (not in git), shuffle and drag-to-reorder, all three hosts, Sonnet 5.5. The browser plays the songs and runs the show; the server (`web/server.py`, reusing `rj/`) writes, voices and serves them. The openers (the first line over each song) are made ahead (`web/make_openers.py`).
  - **Server:** Cloud Run `ai-rj` in Mumbai (2 vCPU / 2 GB, scale to zero, max 1 instance). The Anthropic key is in Secret Manager, and the ~$5 prepaid Anthropic balance is the cost cap.
  - **Keep-warm:** a Cloud Scheduler ping every 10 minutes. Waking from cold takes 35–55s (loading the voice model), and the logs showed the pings keep it awake almost all the time, at about 3% of Cloud Run's free CPU allowance.
  - **Address:** the page itself is on Firebase Hosting at **https://ai-rj-demo.web.app** (free; the page is 69 KB), calling the Cloud Run server directly. Not through a Firebase rewrite, which would count the songs against Firebase's 360 MB/day free transfer and cut requests off at 60s.
  - **Cost at 10–15 visits a month:** song streaming from Mumbai is about $0.05–0.25 a month (no free egress outside North America); Claude's lines are the main cost.
- **Web demo: intros and five more songs (Nov 17):**
  - **Intros:** every show now opens with a pre-voiced intro: the RJ says hello before the first song, which comes in under him so his last word lands on its vocals. There's one per host and song (45), written by the real writer (`web/make_intros.py`) and reviewed before voicing. They replace the old mid-song welcome openers, so the first song's moments are the director's, like any other. Lines made ahead are checked for leaked instructions ("don't mention the station name, I'm told") and time-of-day words.
  - **Five songs with mid-song hooks:** Get Lucky (radio edit), Hey Ya!, Happy, Can't Stop the Feeling! and Shut Up and Dance, versions matched to LRCLIB lengths. Most of the first ten got talk at the end only. In a dry run all five new songs got a drop-in, though mostly in the last minute: the drop-in guide points at "the final chorus going round again".
  - **Page:** the playlist scrolls after 10 songs. Firebase served `app.js` with a 1-hour browser cache, so the first test still ran the old page (no intro): the page files are now `no-cache` (revalidated each visit).
- **Roxy rebuilt from GTA VI's Flash FM (Nov 21–28):**
  - **First pass (Nov 21):** the user's own persona text (an outsider Brit in an LA-like city; obsessions: no guilty pleasures, phones, the city's absurdities; the music-app joke; four ways to introduce a song).
  - **Then from scratch (Nov 27):** from a transcript of Flash FM's two hosts, using only their own talk (no lyrics, adverts or news readers), in our own words. She's now a vain, glamorous British It girl with club-kid slang ("it's giving", "iconic", "period", "say less"), airhead philosophy, overshares and petty grudges, wildly confident one-line song intros, quick hot takes coming out of a song, the car as the club, the news read like homework, and charming chaos. Left out of the original: drug jokes, explicit sex jokes and duo banter. Swearing and pet names stay rationed in code. Her drop-in topics follow the new style. PC, phone and web share the same text (checked to be identical).
  - **Two prompt fixes from previews:** "honestly" and "basically" were in 4 of 6 links, and she addressed a crowd ("ladies and gentlemen"); one explicit line fixed both.
  - **Jump-mode test:** about 20 songs of the Flash FM set (a 77-song Spotify playlist; three GTA VI exclusives aren't on Spotify), with no errors. She repeated one bit going into and out of the same song. Her first bulletin said "the sun's out" near midnight: the weather is for Beverly Hills, but the clock follows the listener's time zone (an existing mismatch).
  - **Web:** her 15 pre-voiced intros rewritten in the new style and deployed; the phone app reinstalled.

## 8. Learning notes (AI/ML voice)

What this project taught, in short. The progress log above has the measurements.

**How Kokoro TTS works**
- **The pipeline:** text → phonemes (espeak-ng, plus a lexicon for English) → an 82M-parameter model that
  predicts durations and acoustics → a built-in vocoder → waveform at 24 kHz.
- **Voices are "style vectors":** one 256-number embedding per text length. Blending two voices is just a
  weighted average of their vectors (`am_onyx:70,am_michael:30`). That's how we auditioned blends in seconds.
- **No pitch control,** so pitch comes from resampling: stretch the waveform by 1/pitch (lower, and slower),
  and ask Kokoro to speak faster by the same factor to cancel the slowdown.
- **Speed isn't uniform:** +15% speed only shortened a line by about 11%, because pauses don't scale exactly.
- **Voice files are just arrays:** the same `voices.bin` holds 54 speakers. We matched the PC's named voices to
  the phone's speaker numbers by comparing vectors (Michael 16, Isabella 22, Adam 11).

**Running models on a phone**
- **Real-time factor is what matters:** the phone voices at about 0.42× real time, so a 15s line takes ~35s and
  a 60s news bulletin ~2.5 min. Everything is scheduled backwards from that: prepared 2 minutes ahead, news a
  full song ahead, one voice engine at a time.
- **Quantization isn't automatically faster:** int8 Kokoro was 1/4 the size and sounded almost the same, but
  it was 2.6–4.1× slower on this phone's CPU, and slightly slower on the PC's x86. int8 only pays off on chips
  with fast int8 instructions (ARM dot-product / i8mm). Measure on the real device.
- **Memory:** the model plus the onnxruntime working set (~1 GB for two voices on the PC) competes with other
  apps. That's the likely source of the lag with three apps open.
- **Comparing audio fairly:** frame-by-frame spectrum comparisons fail when two renders differ in pacing by ±2%,
  because the frames drift apart. Use timing-independent measures instead: the average spectrum ("tone") and
  energy above 8 kHz ("hiss").

**Timing is most of what makes it feel like radio**
- **"Hitting the post":** knowing where the next song's vocals start (from timed lyrics) lets the RJ end right
  on them: start = speech length − intro.
- **Measuring network round trips:** the show measures Spotify's round trips, uses the midpoint of a request as
  its time, gives up on slow readings (a late answer is worse than none), and learns its own start latency.
- **Long pauses have side effects:** after ~60s paused, Spotify dropped the phone as its player. The fallback
  is to press the phone's media key itself.

**Prompting lessons (Claude)**
- **Rules that must hold go in code, not the prompt:**
  - pet names were in 6 of 6 lines until code decided which line may have one;
  - swearing works the same way;
  - Claude rounded "5:23" to "gone half five", so code does the rounding;
  - the director talked on 18 of 19 handovers until code set the mix and removed impossible options.
- **Structured output leaks:** Sonnet's JSON answers sometimes left `}`, `</br>` or a field name
  (`moment_start_seconds_placeholder`) at the end of a line, so every line is cleaned before it's voiced.
- **Verbal tics show up in previews:** "please" in 6 of 6 lines, "honestly" in 4 of 6, release years in 5 of
  6. Each needed one explicit "don't lean on…" rule, and was gone after the next preview.
- **Real news without made-up news:** the host may only use facts from the fetched items, and dates are checked
  in code. Claude couldn't see search results' page ages with the dynamic-filtering search tool, so it
  dropped every story as undated. The fix was to let code date the stories.
- **Personas need examples of technique, not lines:** studying how GTA's hosts build a joke (sincere wisdom →
  dry punchline; bossy order → "please?"; overdramatic → undercut) gave much funnier hosts than adjectives did.
- **Fact slips scale with trivia:** Big Smoke's music nuggets were right about 9 times in 10 on Sonnet; Opus
  slips less on detailed trivia.

**Sound design from scratch**
- **Plucked strings (Karplus–Strong):** a burst of noise in a delay line one period long, softened on every
  pass, rings like a string. Distortion (tanh) plus a cabinet-like band-pass turns it into a rock guitar.
- **Pop and news sounds:** detuned saws ("supersaw"), a sine sweep for kicks, noise bursts for claps and hats,
  a reversed crash as a swell, timpani with a settling pitch, and a two-tone chime.
- **Mixing by numbers:** the voice-over-music level was matched across styles (about 10–12 dB) when it couldn't
  be checked by ear. A sidechain dip under the voice and a soft limiter finish the mix.

**Ethics we kept to**
- **No voice cloning of real people,** and no real people imitated: personas are original, inspired by the feel
  of GTA hosts, with no copied lines.
- **Voice cloning comes later,** and only with a voice we have rights to (your own).
- **Personal use only:** API keys stay in `.env`; the phone APK has the key compiled in, so it isn't shared.

### 2026-11-11: The phone gets the smarter director; no lyric commentary; light dips over instrumental parts
- **Phone port** of the Nov 10 PC work: the brief (length, angle, entry, extra drop-in), drop-ins anywhere, outro and cold
  entries, one song ahead (with the copy-swap matching and dropped lines leaving the host's memory), the length rules, the
  station name 1 in 5, and the line cleanups. Phone limits stay its own (a talk break needs 100 s, a drop-in 45 s; news
  prepared during the song before). Unit tests now check the port against PC values (`ShowLogicTest`, fed by a parity JSON
  made from the Python code): song maps, where the singing ends, break sizing, drop-in windows, line cleanup.
- **Settings text** updated (nothing removed): "Prepare talk breaks" is now the fallback when nothing was prepared ahead;
  the director's description lists what it now decides.
- **User, listening on the phone:** lines about the song itself ("4 scandalous in a row", "we're coming into the part
  with many 'right'" in Only Girl). Cause: the RJ sees timed lyrics for timing, and the director's angles said things like
  "over the chant, a quip about the chant".
  - **Fix (PC + phone):** a shared rule: the lyrics are only for timing; never count, describe, narrate or quote them.
    Angles now have a type (fact, story, listener, life, era, tease, callback, title_play); code allows no type twice
    in a row and a title play at most once in 5 (the schema's enum leaves the others out). A drop-in line that repeats 4+
    words in a row from the lyrics gets one rewrite, else no drop-in (`quotes_lyrics`).
  - Dry run (Roxy): "I've been standing in front of my wardrobe for forty minutes, so I'm in no position to judge"
    (Should I Stay or Should I Go); "1984 promised us robots, and we got group chats".
- **User: the dip over music with no singing should be very light, built in (no setting).** `lyrics.singing_between`
  checks the timed lyrics under the RJ; a drop-in over no singing, or a talk break over song A's vocal-free end and song
  B's intro, dips Spotify only to 90% (`INSTRUMENTAL_DUCK` / `INSTRUMENTAL_LEVEL`). On the phone that's Spotify's own
  volume instead of Android's audio-focus duck (one fixed, deeper depth); if Spotify won't take volume changes, no dip.
  Normal and cold links keep the usual behaviour.

### 2026-11-11/13: A listening run, its fixes, and world news
- **PC `--jump` run with Roxy (Nov 11, 20:51–21:09, 18 songs):** the lyric-commentary fix held ("My entire adult education
  was learning to stay up this late and still function. Top marks, no certificate."; one slip: "Third time she's
  asked..."). The light dip ran on 4 of 6 talk breaks, all over the next song's intro, none wrong. Every song after the
  first was prepared ahead; the West End Girls remaster swap was re-timed. 4 of 6 talk breaks were standard length.
  - **Run end:** the music stopped after a jingle at ~21:09 ("this device doesn't allow volume control", then nothing
    until "Spotify unreachable" at 21:23), and the scheduled 21:20 pause never fired. Most likely the PC went to sleep
    (not confirmed).
  - **Found:** the director misread its memory five times ("the host just dropped in over this song" about the song
    before): lines read "- A -> B: drop-in". "takes its sweet time" came up in three intros. The bulletin ran 75 s.
- **Fixes (PC + phone):**
  - **Director memory spelled out:** "- A: drop-in (one-liner) (then B)", and the prompt says a drop-in was over that
    song and a talk break or ID was at its end, and that the song being decided isn't in the list yet.
  - **Verbal tics found in code:** `repeated_phrases()` finds three-word phrases in two or more of the host's recent
    lines (not mostly common words, not the station name or taglines) and the next line is told to avoid them.
  - **Bulletin cap:** at most 170 words in all parts.
- **World news (user, Nov 13): not only songs and artists, also globally relevant news.** `WORLD_FEEDS` for every station
  (BBC News world, BBC News technology, The Guardian world; NPR left out as mostly US politics, BBC Science as mostly
  UK-local), last 2 days, 6 per feed, marked "[world news]". The guide asks for often one world story people anywhere
  would care about (major events, science, space, tech, global sport or culture; no local or routine politics, crime or
  minor stories), and a calm, joke-free register for serious news. Test bulletin: the Jensen Huang Congress story
  ("alleged" kept), then Dolly Parton's last vocal on a U2 song, then Ryan Seacrest's spray tan; 168 words.

### 2026-11-13: Phone listening session, the meter fix, and LRCLIB on trance
- **Phone session (14:41–15:05):** one ahead worked on the phone (Scandalous's talk break voiced in 23.4 s during the song
  before; Work's drop-in ready as the song began); angles stayed off the lyrics. The USB link dropped for ~15 min and the
  phone's 256 KB log buffer (filled by the loudness meter's native AudioEffect lines, ~10/s) lost those lines: raised to
  16 MB with `adb logcat -G 16M`. The phone's logcat also ignored `-s SpotifyRJ:I` filters; grep on the PC instead.
- **Meter bug:** a drop-in measured -96.0 dB (the Visualizer's silence value) under a chorus and got no dip: the meter had
  lost the output. **Fix:** at -80 dB or below while music plays, the show uses the usual dip and restarts the meter
  (`METER_DEAD_DB` in OnAir.dipFor).
- **User question: long single-track mixes and electronic music.** One moment per Spotify track, drop-ins need timed lyrics,
  and podcasts (episodes) are skipped. Without lyrics, talk breaks are always normal links (song A paused) with the usual
  dip, and no drop-ins.
- **LRCLIB coverage of "Golden Era Trance Anthems" (30 tracks):** 10 marked instrumental (Adagio for Strings, Out Of The
  Blue, Carte Blanche, Duality...), 10 not found at all (lesser-known tracks and remixes), 6 synced (vocal trance: Better
  Off Alone, Adelante, Silence), 2 plain lyrics only, 2 another version only. LRCLIB's `instrumental` flag isn't used yet.
- **Instrumental tracks (user: regular talk breaks as the fallback, and guess from 3 songs up and 3 down):**
  - **Kinds:** each lyrics lookup now records the track's kind in `cache/lyrics/<id>.kind` (synced, plain, instrumental,
    none), using LRCLIB's `instrumental` flag; the lines cache format is unchanged, and entries cached as "none" before
    kinds existed are looked up once more. Same on the phone.
  - **`instrumental(track, before, after)`:** marked instrumental; or, for a track LRCLIB doesn't know, at least 3 of the 3
    songs before and 3 after with a known kind and two thirds or more of them instrumental. Otherwise: regular behaviour.
    On "Golden Era Trance Anthems": 10 marked, 2 guessed (Ground State 3/4, Firefly 2/3); mixed vocal/instrumental
    stretches stay on the fallback (Medusa: 3 of 5).
  - **What changes for an instrumental track:** drop-ins are possible (no lyrics: a 15–25 s stretch well into the track,
    light dip); a talk break into an instrumental next track runs over the beat (no pause; the next track's "intro" is the
    25 s cap); the director is told the song is instrumental. The PC prefetches the next 3 songs' lyrics so the guess has
    them. Dry run: "Now System F with Out Of The Blue, no words at all, just a beat-driven rush. Don't think, just ride it."
    over the beat; a drop-in at 1:44 of Out Of The Blue. Unknown tracks: regular talk breaks (normal links).
