# How Spotify AI RJ Works

A guide to the architecture, system design and code of this project, for revising it later and for explaining
it in an interview. It assumes you know what the app *does* (see [README.md](../README.md)); this is about
*how* and *why*. The full history of decisions and measurements is in [PROJECT_LOG.md](../PROJECT_LOG.md).

**Contents**
1. [The 30-second pitch](#1-the-30-second-pitch)
2. [The problem and the constraints that shaped the design](#2-the-problem-and-the-constraints-that-shaped-the-design)
3. [System architecture](#3-system-architecture)
4. [The show loop: the heart of the system](#4-the-show-loop-the-heart-of-the-system)
5. [The five moments, with timing diagrams](#5-the-five-moments-with-timing-diagrams)
6. [Code map: PC (Python)](#6-code-map-pc-python)
7. [Code map: phone (Android / Kotlin)](#7-code-map-phone-android--kotlin)
8. [Deep dives: how the important pieces work](#8-deep-dives-how-the-important-pieces-work)
9. [Concurrency model](#9-concurrency-model)
10. [Configuration: where every setting lives](#10-configuration-where-every-setting-lives)
11. [Failure modes and how they're handled](#11-failure-modes-and-how-theyre-handled)
12. [Testing and the dry-run tools](#12-testing-and-the-dry-run-tools)
13. [Design decisions and trade-offs (interview talking points)](#13-design-decisions-and-trade-offs-interview-talking-points)
14. [Likely interview questions, with answers](#14-likely-interview-questions-with-answers)
15. [Glossary](#15-glossary)

---

## 1. The 30-second pitch

> I built an AI radio host for Spotify. While your playlist plays, it watches what's playing through the Spotify
> Web API, decides what each song ending should get (a talk break, a short line over the chorus, a station
> jingle, a news bulletin, or nothing), has Claude write the line in a host's persona, voices it locally with
> an open-source TTS model (Kokoro), and plays it timed to the music: for example finishing the last word exactly
> as the next song's vocals start, using timed lyrics. It runs as a Python app on the PC and as a native Android
> app with on-device TTS. There are three hosts with their own voices, personalities, jingles and news.

The interesting engineering is in four places:
- **Timing:** coordinating a remote player we don't control with audio we generate.
- **Latency hiding:** preparing every line before it's needed, sized to how fast each device voices.
- **Reliable LLM behaviour:** deciding in code what must not go wrong, and leaving creativity to the model.
- **Running an ML model on a phone:** within its CPU and memory budget.

---

## 2. The problem and the constraints that shaped the design

The goal: radio-style talk between and over songs, on top of Spotify. Almost every design decision follows from
these constraints:

| Constraint | Consequence in the design |
|---|---|
| **We can't touch Spotify's audio** (DRM). No raw stream, no mixing. | The voice plays as a **separate audio stream**. To make room for it, we **control** Spotify: dip its volume, pause it, skip it. On the phone, the dip uses Android **audio focus ducking**. |
| **Spotify's audio analysis is closed to new apps** (403). There's no beat or section data. | We use **timed lyrics** from LRCLIB in its place. "When does singing start" = where the intro ends; repeated lines near the end = hooks to talk over. |
| **We only see the player through polling** (`GET /me/player`), with network delay. | A **polling loop**: timing from the polled position plus the local clock, request-midpoint timestamps, and short timeouts on last-moment checks. |
| **Writing (Claude) and voicing (TTS) take seconds**: about 5s for Claude; voicing at about 2× faster than real time on the PC, but 0.42× (slower than real time) on the phone. | Every line is **prepared ahead** of its moment: on the PC a whole song ahead (one ahead: the next song's lines are written and voiced while this one plays), on the phone 2 minutes ahead, and a full song ahead for news. |
| **LLMs are creative but not reliable** at counting, timing and rationing. | **Code decides** anything with a rule (how often, when, what's possible); **Claude decides** wording and judgement (what to say, which hook works). |
| **The phone is a mid-range Android** (Redmi Note 11T), with an aggressive battery manager (MIUI). | A foreground service with a wake lock, one voice engine at a time, and conservative lead times. |

---

## 3. System architecture

### Components

```mermaid
flowchart LR
    subgraph Device ["PC (Python) or Phone (Kotlin)"]
        Loop["Show loop: phase4.py / OnAir.kt"]
        Clock["Format clock + optional Director"]
        Writer["Writer: RJWriter + Prompts"]
        Voice["Voice: Kokoro TTS, local"]
        Lyrics["Lyrics: LRCLIB + disk cache"]
        News["News: feeds, search, weather"]
        Player["Audio out: sounddevice / AudioTrack"]
    end
    Spotify["Spotify Web API (controls the Spotify app)"]
    Claude["Claude API (Sonnet 5.5)"]
    LRCLIB["lrclib.net"]
    Feeds["RSS feeds, web search, Open-Meteo"]

    Loop -- "poll playback and queue" --> Spotify
    Loop -- "pause, next, volume" --> Spotify
    Loop --> Clock
    Loop --> Writer
    Writer -- "prompt, then line" --> Claude
    Loop --> Lyrics
    Lyrics --> LRCLIB
    Loop --> News
    News --> Feeds
    News --> Writer
    Writer --> Voice
    Voice --> Player
```

**Layers:**

| Layer | PC | Phone | Job |
|---|---|---|---|
| Orchestration | `phase4.py` (+ `phase3.on_air`) | `OnAir.kt`, run by `RJService.kt` | Watch the player, decide moments, schedule and run them |
| Decision | `rj/format_clock.py`, `rj/director.py` | `FormatClock.kt`, `Director.kt` | What does this song's ending get? |
| Writing | `rj/writer.py`, `rj/prompts.py`, `rj/hosts.py` | `RJWriter.kt`, `Prompts.kt`, `Hosts.kt` | Build the prompt, call Claude, clean the line |
| Knowledge | `rj/lyrics.py`, `rj/news.py` | `Lyrics.kt`, `News.kt` | Timed lyrics; news, weather, search |
| Voice | `rj/voice.py` | `RJVoice.kt` | Text → audio (Kokoro); playback; ducking |
| Platform | `rj/spotify_client.py` | `SpotifyApi.kt`, `SpotifyAuth.kt`, `LevelMeter.kt`, `RJSettings.kt` | Auth, HTTP, loudness meter, settings |
| Assets | `jingle.py` → `audio/` | `assets/` (from `audio/`) | Synthesized jingles and news stings |

**One idea, two implementations.** The PC version came first (Python is quicker for experiments). The phone
version is a **port** with the same logic and the same prompt text. Prompts are mirrored by hand:
`rj/prompts.py` ↔ `Prompts.kt`. That's a known weakness (they can drift); a shared prompt file is on the roadmap.

### Data flow for one talk break

```mermaid
sequenceDiagram
    participant L as Show loop
    participant S as Spotify API
    participant Ly as Lyrics (LRCLIB)
    participant W as Writer
    participant C as Claude
    participant V as Voice (Kokoro)

    L->>S: GET /me/player (poll)
    Note over L: song has ~45s left (PC) / 120s (phone)
    L->>S: GET /me/player/queue → next song
    L->>Ly: timed lyrics of next song
    Ly-->>L: vocals start at 8.4s (the "intro")
    L->>W: write_link(ended, upcoming, intro=8.4s, on_air_in=…)
    W->>C: persona + guide + time/station/pet-name/swear rules + songs + recent lines
    C-->>W: "Rihanna just told us not to stop the music…"
    W-->>L: cleaned line
    L->>V: synth(line) → 14.1s of audio
    Note over L: start = 14.1 − 8.4 = 5.7s before song A ends
    L->>L: wait until 5.7s before the end
    L->>V: play (Spotify ducked)
    Note over S: song A ends, song B starts by itself
    Note over V: last word lands as song B's vocals begin
```

---

## 4. The show loop: the heart of the system

Both versions run the same loop. It polls Spotify every ~0.25–2 seconds (faster near a moment) and keeps a small
amount of **per-song state**.

> **PC and phone (Nov 13, 2026):** both run the show described in this section and in §5 and §8.3: the
> director's brief (moment + length + angle + entry), drop-ins anywhere in the song, talk-break entries, two
> moments in one song, preparing **one song ahead**, light dips over parts with no singing, and instrumental
> tracks. The phone's own limits stay slower (a talk break needs 100 s of song left, a drop-in 45 s), and the
> phone's unit tests check its logic against values from the PC code.

```mermaid
flowchart TD
    W["Waiting: nothing playing"] --> N["New song: track id changed"]
    N --> M{"Prepared during the last song for this song?"}
    M -- "yes (same song, or another copy of it)" --> U["Use that brief and its prepared lines"]
    M -- "no" --> D["Decide now: news, director or format clock"]
    U --> P
    D -- "straight" --> X["Done"]
    D -- "drop-in: plan now" --> P["Preparing: write + voice the line"]
    D -- "others: when the lead time is reached" --> P
    P --> R["Ready"]
    R -- "this song's moments are ready" --> A["One ahead: decide + prepare the next song's moments"]
    R -- "position reaches the start time" --> O["On air: voice plays, Spotify ducked"]
    O --> X
    X -- "track id changes" --> N
    P -- "song skipped: cancel, start over" --> N
```

**Per-song state** (the variables are named almost the same in Python and Kotlin):

| Variable | Meaning |
|---|---|
| `current_id` / `currentId` | The track we're tracking; a different id = a song change |
| `kind` | What this song's ending gets: `straight`, `station_id`, `talk_break`, `drop_in`, `news` |
| `plan_future` → `plan` | The drop-in being prepared, then ready |
| `switch_future` → `switch` | The talk break, ident or news being prepared, then ready (a "switch" = a handover between songs) |
| `done` | This song's moment has happened, or been given up |
| `length`, `angle`, `entry` | From the brief: how long he talks, what about, and where a talk break comes in |
| `extra`, `extra_plan` | A second moment: a drop-in earlier in a song that also gets a talk break or ID |
| `ahead` | The next song's brief and its moments being prepared during this song |

**On each poll:**
1. **Read playback:** track, `progress`, `remaining = duration − progress`.
2. **If the track changed:**
   - if the next song was prepared during the last one (`ahead`) and this is that song, **use its brief and its
     prepared lines** (`match_song`: the same id, or the same title and artist, since Spotify sometimes plays
     another copy than its queue showed; another copy with a different length keeps the brief but re-times the
     drop-in);
   - otherwise cancel what was prepared (and take its line out of the host's memory) and **decide now**: news if
     due, else the director (if on), else the format clock with a random length;
   - if `drop_in` (or an extra drop-in), start planning immediately unless it's already prepared.
3. **One ahead:** once this song's moments are ready, decide the next song's brief and write + voice its drop-in
   or talk break in the background, on the same single worker. Songs due a news bulletin are skipped.
4. **Extra drop-in, then drop-in:** when a plan is ready, wait until its start time, then `drop_in()`. If Claude
   found no good spot for the main drop-in, switch `kind` to `talk_break`; an extra drop-in is just skipped.
5. **Talk break / station ID / news:** when `remaining ≤ lead time`, start preparing (unless prepared ahead; a
   talk break prepared ahead is checked then, and rewritten if the song after it has changed). When ready, and
   when `remaining ≤ start_before_end`, go **on air**.

`phase4.py: main()` is that loop. On the phone it's `OnAir.run()`, a coroutine. Everything the PC show prints also
goes to `logs/show-<date>.log`.

---

## 5. The five moments, with timing diagrams

Time flows left to right; `|` marks song A's end.

### Straight
```
song A ──────────────────────────| song B ──────────
```
Nothing. Spotify moves on by itself.

### Station ID (spoken ident)
```
song A ──────────────╲ (ducked) | song B ──────────
             🎙 "You're locked in to Lowrider…"
             ↑ starts 3.5s before the end (songs fade out; IDENT_OVER_A_S)
```
Idents are **pre-voiced at startup** (the PC voices them when the show starts; the phone caches them on disk
forever, keyed by text + voice + speed).

### Station ID (jingle) and news bulletin: played *between* songs
```
song A ────────────╲ ⏸ (paused at its end)                 ┌ song B ─────
                 🎵 jingle / 📰 [intro] story ♪ story [outro] ┘
                 ↑ starts 1.5s before the end               ↑ song B starts 1.0s before
                                                              the jingle ends (under its ring-out)
```
A jingle is music, so it can't play *over* a song. Song A is paused at its end (`PAUSE_GUARD`, a little before
our estimated end so Spotify doesn't advance first), and song B is started with `next` near the end.

### Talk break that "hits the post"
```
song A ────────────╲ (ducked)       | song B intro (ducked) ──| vocals ──
            🎙 "…here's Rihanna with 'Umbrella'"              ↑
            ↑ start = speech − intro                last word lands here
```
**The math** (`prepare_talk_break`):

```
intro = when the next song's vocals start (timed lyrics, first non-credit line)
speech = real length of the voiced line
start_before_end = clamp(speech − intro, 2s, 25s)
```

The RJ starts `start_before_end` seconds before song A ends. Song A plays out, song B starts **by itself**, and
he finishes `intro` seconds into song B, exactly on the vocals. Claude is told the target length up front, about
3 words a second, so the line comes out roughly right.

**The target length comes from the break's length** (PC, `writer.post_total`): one-liner 3–6s, short 7–12s,
standard 13–19s, long 20–25s (`station.LENGTHS`; 25s is the ceiling). It aims to cover the intro plus ~4s of
song A, within that range. **If the intro is longer than the break**, he stops before the vocals and the intro
plays on, which is fine (the director knows this when it picks a short break over a long intro).

**If the next song sings straight away** (intro < 1.5s), or we don't know, it's a **normal link**: start
`TALK_OVER` seconds before the end, pause song A at its end, and start song B under his last few words
(`overlap`), at low volume, then swell it up.

**Where he comes in (the entry, PC):** the director also picks one of three ways into a talk break:
```
over_end (as above)  song A ──────────────╲ 🎙 ─────| song B intro ──| vocals
outro                song A ── last sung line | 🎙 instrumental outro ─| song B …
                                              ↑ in 0.5s after the singing ends (outro of 6–30s only)
cold                 song A ──────────────────────| ⏸ 🎙 (just the voice) ┌ song B
                                                                        ↑ under his last words
```
- **`outro`:** `director.outro_tail()` finds where the singing ends (`lyrics.vocals_end`). The break is sized by
  `writer.outro_plan()` to cover the outro plus the next song's intro, bringing a too-long length down. It's
  prepared that much earlier.
- **`cold`:** for a big ending that shouldn't be talked over. Song A plays out and pauses, he talks, song B swells
  in under his last words (`COLD_START_S`).

### Drop-in
```
song A ── verse ── [ chorus / chant ──────────── ] ── outro ──| song B
                         ↑ +2.5s "let it land"
                         🎙 "Shoulders at least. I can tell." (music dipped)
```
1. **Claude reads the timed lyrics** and returns JSON: the moment's start/end, when to start talking, and the
   line. It is allowed to say "no good spot". It reads the **whole song** from where a drop-in could start (`writer.drop_in_window`: from when it can be
   ready, and at least 30s in, to 15s before the end) and can pick a mid-song spot (a groove after a chorus, a
   breakdown, a chant going round), with verses, the first big chorus and solos to avoid. A line under 3 words
   or a start outside the window is refused before voicing.
2. **The line is voiced.** Only then do we know its real length.
3. **`fit_drop_in`** adjusts the start: at least `SETTLE_IN_S` (2.5s) into the moment, moved earlier if the line
   would run past the moment's end.
4. **Abandon checks:** if the line would end within 10s of the song's end, or the moment has already passed,
   it's abandoned (and becomes a talk break).

During the line, the music **dips**. The PC uses Spotify volume (to 80%). The phone uses Android audio-focus
ducking, *or* skips the dip if the music is quiet, measured by `LevelMeter` (see §8.10).

### Two moments in one song
```
song A ── [ chant ] ──────────────────────────╲ 🎙 talk break ──| song B
              🎙 extra drop-in                ↑ the song's ending as usual
              ↑ finishes ≥ 45s before the end (DROP_IN_BEFORE_BREAK_S)
```
A song that gets a talk break or a station ID can also get a drop-in earlier in it (`brief["extra"]`), prepared
like any drop-in. Code only blocks what can't be delivered (timed lyrics and room before the ending) and two such
songs in a row; the director is told the window ("between 1:10 and 3:14") and aims for roughly one song in four
or five. A talk break followed by a drop-in early in the next song needs nothing special.

---

## 6. Code map: PC (Python)

```
phase4.py              the show (entry point)
phase3.py              on_air(): the handover engine; Volume (dip/swell); skip key
phase1.py, phase2.py   earlier steps (print now-playing; write links as text): still runnable
rj/
  hosts.py             Host + Station dataclasses; HOSTS = {rock, pop, hiphop}; reads voice/model from .env
  station.py           shared rates: STATION_ID_EVERY, TAGLINE_EVERY, TIME_CHECK_EVERY, SWEAR_EVERY,
                       JINGLE_EVERY, FORMAT_MIX
  prompts.py           ALL prompt text (persona pieces, guides, JSON schemas, director, news)
  writer.py            RJWriter: builds prompts, calls Claude, cleans lines; spoken_time; fit_drop_in
  voice.py             RJVoice: Kokoro via kokoro-onnx; voice blends; pitch; gain + soft limiter; playback
  lyrics.py            LRCLIB fetch + disk cache; first_vocal (intro length); ending_excerpt
  format_clock.py      FormatClock: shuffle bag of moments; remaining()/take() for the director
  director.py          Director: feasibility filter + Claude's pick + fallback
  news.py              RSS feeds, artist web search, Open-Meteo weather; write_segment; assemble; build_segment
  spotify_client.py    get_spotify(): spotipy with a safer PKCE login (_ShowSafePKCE)
jingle.py              synthesizes station jingles and news stings (numpy only)
voice_audition.py, preview_persona.py, plan_dropins.py, simulate_director.py, simulate_news.py,
tts_lightweight.py, make_test_playlist.py      experiments and dry runs (see §12)
```

### `phase4.py`: the show

| Function | What it does |
|---|---|
| `main()` | Load the host, writer, voice; pre-voice the idents; load the jingles; then the **poll loop** (§4) |
| `prepare_talk_break(sp, writer, voice, track, song_end)` | Queue → next song → its intro from lyrics → `write_link` (hit-the-post or normal) → `synth` → returns a dict with `start_before_end`, `overlap`, `pause_song_a` |
| `plan_drop_in(sp, writer, voice, track, progress)` | Lyrics → `writer.plan_drop_in` → `synth` → `fit_drop_in` → returns the plan |
| `prepare_ident(sp, idents, jingles, count)` | Every `JINGLE_EVERY`-th ID is a jingle, otherwise the next spoken ident |
| `prepare_news(…)` | `news.build_segment` → a switch dict like a jingle (plays between songs) |
| `drop_in(sp, voice, plan, playback)` | Fade Spotify to 80%, play the voice, fade back up |
| `load_jingles(host)` | `audio/jingles/<station>_*.wav`, scaled by `JINGLE_GAIN` |
| `prefetch_next(sp)` | Fetches the next song's lyrics in the background, so they're cached when needed |

All the slow work (`prepare_*`, `plan_*`) runs on a **single background worker thread**
(`ThreadPoolExecutor(max_workers=1)`). The loop only checks `future.done()`.

### `phase3.py: on_air()`: the handover engine

The one function every talk break, ident, jingle and bulletin goes through on the PC:

```
on_air(prepared, playback, overlap, pause_song_a):
    start the voice (non-blocking: sounddevice)
    dip Spotify to DUCK (Web API volume)
    while the voice has more than `overlap` seconds left:
        if S was pressed → stop the voice, pause, break           (skip)
        if pause_song_a and song A is about to end → pause it      (hold song B back)
        every 1s: did Spotify move on early? → pause it
    if paused: volume → SWELL_FROM, start song B (next, or restart it if it already changed),
               fade up over SWELL_SECONDS                          (the "swell")
    else:      song A ended by itself; fade back to full
    finally:   restore the listener's volume, always
```
`Volume` remembers the user's real volume and **always restores it** (`finally`), even on errors or Ctrl+C.

### `rj/writer.py`: how a prompt is built

Every request is a **list of parts** joined into one user message, with the **persona as the system prompt**:

```
system  = persona(host)  =  PERSONA_IDENTITY (name, station, format)
                          + PERSONALITIES[host.key]
                          + SHARED_RULES
user    = [GUIDE for this kind of moment]
        + _shared():   time instruction       (exact time 1 line in TIME_CHECK_EVERY, else just part of day)
                       station ID instruction (1 in STATION_ID_EVERY; tagline on every other one)
                       pet-name instruction   (host.pet_name_every)
                       swearing instruction   (host.swear_every; 0 = not rationed)
        + the songs, the timing rules / lyrics
        + _recent_lines() (last RECENT_LINES = 10 things he said: don't repeat)
        + "write it now"
```

| Method | Used for | Effort / format |
|---|---|---|
| `write_link(ended, upcoming, intro_s, total_s, on_air_in_s)` | Talk breaks | effort `low`; plain text |
| `plan_drop_in(current, upcoming, excerpt, progress_s)` | Drop-ins | effort `medium`; **JSON schema** (`DROP_IN_SCHEMA`) |
| `choose_moment(…)` | The director | effort `low`; JSON with the `choice` enum **limited to allowed options** |
| `_ask(parts, output_config, max_tokens)` | All of them | `client.beta.messages.create` with server-side refusal fallbacks |

**Helpers:**
- **`_clean(line)`** strips what Sonnet sometimes leaks from JSON answers: quotes, `{}[]`, HTML tags like
  `</br>`, and words with underscores (field names).
- **`spoken_time(t)`** rounds the time to radio wording: "coming up to half past nine".
- **`fit_drop_in`**: see §5.

---

## 7. Code map: phone (Android / Kotlin)

```
MainActivity.kt        login, now playing, Start/Stop/Skip RJ, Settings (edited as a draft, applied on Save)
SettingsScreen.kt      Compose UI for RJSettings
rj/
  RJService.kt         foreground service: notification (Skip/Stop), wake lock, runs OnAir; starts LevelMeter
  RJ.kt                app-wide singletons (voice, settings, writer), status flows, skip requests, event log
  OnAir.kt             the show loop (port of phase4 + phase3.on_air), drop-ins, dips, handovers, news slot
  RJWriter.kt          prompts → Claude (Anthropic Java SDK); writeLink, planDropIn, chooseMoment, writeNews,
                       searchNews; clean(), spokenTime(), fitDropIn()
  Prompts.kt           mirror of rj/prompts.py
  Hosts.kt             Host/StationInfo; ROCK, POP, HIPHOP (speaker numbers in the Kokoro voice file)
  Station.kt           shared rates + FORMAT_MIX
  FormatClock.kt       Moment enum + shuffle bag
  Director.kt          program director (feasibility filter, look-ahead, timeout fallback)
  News.kt              feeds (XmlPullParser), weather, web search, bulletin assembly
  Lyrics.kt            LRCLIB + cache (same cache format as the PC)
  RJVoice.kt           sherpa-onnx Kokoro; synth with pitch; ident cache; jingles/news from assets;
                       Playing (AudioTrack + audio focus + LoudnessEnhancer); media keys
  LevelMeter.kt        output loudness via Visualizer on session 0 (needs RECORD_AUDIO)
  RJSettings.kt        SharedPreferences-backed settings; draft()/copyFrom() for Save-or-discard
spotify/
  SpotifyAuth.kt       PKCE login through a loopback server on 127.0.0.1; token refresh
  SpotifyApi.kt        Web API calls (playback, queue, play/pause/next/seek/volume/transfer); Track/Playback
```

### How the app is wired

```mermaid
flowchart TB
    UI["MainActivity (Compose UI)"] -- "Start RJ" --> Svc["RJService: foreground service, wake lock, notification"]
    UI -- "Skip RJ" --> RJ["RJ singletons: voice, settings, writer, status, skip, events"]
    Svc -- "launches" --> OnAir["OnAir.run()"]
    OnAir --> RJ
    OnAir --> Api["SpotifyApi"]
    Api --> Auth["SpotifyAuth (PKCE)"]
    OnAir --> Writer["RJWriter, calls Claude"]
    OnAir --> Voice["RJVoice, sherpa-onnx Kokoro"]
    OnAir --> Lyrics["Lyrics, LRCLIB"]
    OnAir --> NewsK["News"]
    OnAir --> Dir["Director / FormatClock"]
    Svc --> Meter["LevelMeter (Visualizer)"]
    RJ -- "status and events (StateFlow)" --> UI
    Notif["Notification: Skip / Stop"] --> Svc
```

**Why a foreground service:** Android kills background work, so the show runs in a service with a visible
notification and a `PARTIAL_WAKE_LOCK`. That keeps the CPU awake with the screen off, which is needed because
voicing takes minutes. The manifest declares `foregroundServiceType="mediaPlayback"`.

### `OnAir.kt`: the key functions

| Function | Equivalent on the PC | What it adds on the phone |
|---|---|---|
| `run()` | `phase4.main()` | Coroutines (`supervisorScope`, `async`); the director decides in the background; news prepared a song ahead |
| `prepareTalkBreak(track, songEndMs)` | `prepare_talk_break` | Same math (`startBeforeEndS = clamp(speech − intro, 2, 25)`) |
| `planDropIn(track, progressS)` | `plan_drop_in` | Same, then `RJWriter.fitDropIn` |
| `prepareIdent(...)` / `prepareNews(...)` | `prepare_ident` / `prepare_news` | Jingles and bulletins are stereo (`channels = 2`) |
| `dropIn(plan, playback, readAtMs)` | `drop_in` | **`dipFor()`** (loudness-aware dip), Android ducking or Spotify volume; skip check |
| `goOnAir(switch, playback, readAtMs, alreadyChanged)` | `phase3.on_air` | Audio-focus ducking, learned start latency, `onDevice()` retries, skip |
| `quickPlayback(maxMs)` | — | A position check that gives up after 1.5s, so a slow network can't make a moment late |
| `onDevice(deviceId, log, mediaKey) { … }` | — | Spotify dropped the phone → transfer playback and retry → else press the media key |

**Ducking on the phone uses audio focus, not volume.** `RJVoice.Playing` requests
`AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK`, and Android lowers Spotify automatically. When Spotify grabs focus back (it
does when a new song starts), the app **re-requests** it immediately, to keep Spotify ducked under the RJ's last
words. Releasing focus brings Spotify back up smoothly: the "swell". The voice itself goes through
`LoudnessEnhancer` (+8 dB with built-in limiting) so it sits above the music.

---

## 8. Deep dives: how the important pieces work

### 8.1 Hosts and personas: data, not code
A host is a dataclass (`Host`, `Station` in `rj/hosts.py`; `Host`, `StationInfo` in `Hosts.kt`):

| Field | What it holds |
|---|---|
| `key`, `rj_name` | The host's id and on-air name |
| `voice`, `voice_speed`, `voice_pitch` | The Kokoro voice and how it's tuned |
| `station` | Name, frequency (written and *spoken*), format, taglines, idents |
| `pet_name_every`, `swear_every` | How often pet names and swearing are allowed |

The **personality text** lives in `prompts.PERSONALITIES[key]`, and the **drop-in topics** in
`prompts.DROP_IN_TOPICS[key]`. Adding a host means: one `Host` entry, a personality, topics, a voice in `.env`,
and the same on the phone (with the speaker number). Nothing else changes: everything downstream is
host-agnostic.

### 8.2 Format clock (`format_clock.py`)
A **shuffle bag**. Fill a bag with the mix (2 straight, 2 IDs, 3 talk breaks, 3 drop-ins), shuffle it, and
draw one per song; refill when empty. That gives an **exact** mix in every 10 songs with no long streaks, unlike
random choice, which can give 4 talk breaks in a row. For the director, `remaining()` shows what's left in the
round, and `take(kind)` uses one up (or "borrows" if none are left).

### 8.3 Program director (`director.py` / `Director.kt`): LLM plus guardrails
```mermaid
flowchart TD
    A["New song"] --> B["Fetch lyrics for this song and the next; peek cached lyrics for 4 more"]
    B --> C{"Feasibility filter (code)"}
    C -- "always" --> D1["straight, station ID"]
    C -- "enough of the song left: 45 s PC, 100 s phone" --> D2["talk break"]
    C -- "timed lyrics and time to plan" --> D3["drop-in"]
    D1 --> E["Keep what is also left in the clock's round"]
    D2 --> E
    D3 --> E
    E -- "nothing left" --> F["Borrow: use all feasible options"]
    E -- "one option" --> G["Take it, no Claude call"]
    E -- "two or more" --> H["Claude picks: lyrics, intro, 4 songs ahead, last 6 decisions; JSON enum = allowed options"]
    F --> H
    H --> I["clock.take(choice)"]
    H -- "error or over 20 s" --> J["clock.next() fallback"]
```
**Why it's built like this** (from the experiment in `simulate_director.py`):
- **Free choice** talked on 18 of 19 handovers.
- **The hybrid** (the clock sets the mix, Claude places it) matched the mix exactly and placed moments well.
- **Feasibility** is decided in code, because Claude spent a talk break on an 8s intro while seeing a 30s intro
  coming. It's bad at timing arithmetic.

**The brief (PC, Nov 10).** The director now answers with a whole brief, not just the moment:

| Field | What it is | Guardrail in code |
|---|---|---|
| `choice` | straight / station ID / talk break / drop-in | the clock's round + feasibility, as above |
| `length` | one-liner, short, standard or long (3–25s) | `format_clock.Lengths`: drop-ins at most short; one long in `LONG_EVERY = 8`; after `SHORT_RUN_MAX = 3` quick talk breaks, the next is standard or long; a disallowed length comes down to the nearest allowed one |
| `angle` | one short direction for the host: a fact, a joke on the title or era, a callback, a tease, the mood | the host gets it as "a direction, not a script" and is told not to reuse its wording |
| `entry` | over_end / outro / cold (talk breaks) | outro only when the song has a 6–30s instrumental outro and time to prepare |
| `also_drop_in` + its length and angle | a second moment in this song | only when there's room before the ending, never two such songs in a row |

**What it sees:** the song's shape from its timed lyrics (`lyrics.shape`: where the vocals start, stretches
without vocals, where the singing ends), the song's timed lyrics from where a drop-in could start, the next song
and its intro, 4 songs ahead, the last 6 decisions, **the host's last 8 lines on air** (to vary angles and set up
callbacks), which lengths and entries are possible, and the day and part of day as background only (when it put
"Tuesday afternoon" in its angles, it became a tic, overriding the host's own rationing of time mentions).

**One ahead:** the director decides the *next* song's brief as soon as this song's moments are ready, so its
lines can be written and voiced in the background (§4).

### 8.4 Timed lyrics (`lyrics.py` / `Lyrics.kt`)
- **`fetch(title, artist, album, duration, track_id)`:**
  - **Lookup:** LRCLIB's exact `/api/get` first; if that fails, `/search`, accepting a result whose length is
    within ±3s (different edits have different timings).
  - **Statuses:** FOUND, NOT_FOUND or NETWORK_ERROR. Only found and not-found are cached
    (`cache/lyrics/<track_id>.json`); network errors are retried next time.
- **`first_vocal(lines)`:** the first line that isn't a credit ("Lyrics by…"). That gives the **intro length**
  for hitting the post.
- **`ending_excerpt(lines, duration)`:** the last ~100s as `m:ss.s` lines, with gaps marked. This is what Claude
  reads to pick a drop-in moment.
- **`peek(track_id)`:** cache only, no network. The director uses it for the look-ahead.

### 8.5 Voice: Kokoro (`voice.py` / `RJVoice.kt`)
- **The model:**
  - **Pipeline:** text → phonemes (espeak-ng) → Kokoro (82M parameters) → 24 kHz audio.
  - **Runtimes:** ONNX on both platforms, via `kokoro-onnx` on the PC and `sherpa-onnx` (AAR) on the phone.
- **Voices are style vectors** (256 numbers). A blend like `"am_onyx:70,am_michael:30"` is a weighted average
  (`RJVoice._blend`).
- **Pitch by resampling:**
  1. Kokoro has no pitch control, so ask Kokoro for `speed / pitch`.
  2. Resample to `1/pitch` of the length: this changes pitch and duration together, and step 1 cancels the
     duration change.
- **Loudness:**
  - **PC:** `_louder()` applies `RJ_VOICE_GAIN` with a soft limiter above 0.9.
  - **Phone:** `normalize()` lifts the peak to just under full scale, then `LoudnessEnhancer` adds +8 dB at
    playback.
- **The phone has one engine,** guarded by a `Mutex`: the native model isn't thread-safe, and two jobs would
  only slow each other down.
- **Ident cache (phone):** idents are voiced once and saved, keyed by `text|speaker|pitch|speed`.

### 8.6 Talk-break timing and the network
- **Request midpoint timing:** a poll's progress reading is treated as true at the **midpoint** of the request
  (`readAtMs`).
- **Last-moment checks (`quickPlayback`, phone):** they give up after 1.5s and time from the last reading plus
  the phone's clock. Once, a slow 8s check made an ident start 7s late; that's why.
- **Learned start latency (phone):** the app measures how long starting song B takes, and starts it that much
  earlier next time (smoothed).
- **`PAUSE_GUARD` (0.6s):** pause song A slightly before its estimated end, so Spotify doesn't advance first.

### 8.7 Writing reliability
- **Code decides:**
  - **Rates:** time checks (1 in 6), station IDs (1 in 3, tagline on every other one), pet names
    (Roxy: 1 in 6), swearing (1 in 5; Big Smoke: unrationed), jingles (1 in 2 IDs), news (1 in 10).
  - **Time wording:** the time is computed for when the line **airs** (`on_air_in_s`) and rounded in code
    (`spoken_time`).
- **Claude decides:** the words, which hook works, and which story to pick.
- **The output is distrusted:** every line goes through `_clean()` / `clean()`.
- **Memory:** the last 10 lines are sent with every request, so jokes don't repeat.
- **Refusals:** `fallbacks: "default"` (a server-side fallback model) plus a scripted fallback link
  (`SWITCHOVER_FALLBACK`), so a refusal never means silence.

### 8.8 News bulletins (`news.py` / `News.kt`)
```mermaid
flowchart LR
    F["RSS feeds per station: newest 8 each, last 7 days"] --> P["Pool of news items"]
    G["World news feeds (BBC, The Guardian): newest 6 each, last 2 days"] --> P
    S["Web search about the next song's artist"] -- "dated in code from page age, last 14 days" --> P
    W["Open-Meteo weather, every other bulletin"] --> Wr
    P --> Wr["write_segment in the host's persona: JSON with opening, stories, closing"]
    Wr --> V["Voice each part"]
    V --> A["Assemble: intro jingle, opening, story, chime, story, closing, outro jingle"]
    A --> Clip["One stereo clip, played between songs"]
```
- **Facts only from the items.** The writer may only use facts in the fetched items, never its memory. At most
  1 story about the next song's artist.
- **Not only music:** items from the world feeds are marked "world news"; the guide asks for often one story people
  anywhere would care about (major events, science, space, tech, global sport or culture; no local or routine
  politics, crime or minor stories), told calmly and without jokes when it's serious. At most 170 words in all.
- **Dates checked in code.** Claude can't reliably judge recency (with one search tool version it couldn't even
  see the dates), so code dates each story from the search result's page age and drops anything stale.
- **Timing on the phone:** a ~60s bulletin takes ~2.5 min to voice, so it's prepared during the **song before**
  its slot, after that song's own moment is voiced.
- **After a long pause:** Spotify may have dropped the phone as its player by the end of the bulletin; the
  media-key fallback starts song B anyway.

### 8.9 Jingles (`jingle.py`): synthesis with numpy only
- **Guitars:** Karplus–Strong. A noise burst circulates in a delay line one period long and is averaged on each
  pass, so it rings like a string. Then tanh distortion and a "cabinet" band-pass, double-tracked left and right.
- **Pop:** supersaw chords (several detuned saws per note), a sub bass, plucks, bells (inharmonic partials), and
  a noise riser.
- **Drums:** kick = a sine sweeping down in pitch; snare and clap = filtered noise bursts.
- **News stings:** staccato string pulses, synth brass whose tone opens up as it swells, timpani with a settling
  pitch, Morse beeps, a two-tone chime, and a reversed cymbal swell.
- **The mix:** a sidechain dip under the voice, convolution reverb (a decaying-noise impulse response), and a soft
  limiter. The voice-over-music level was matched by measurement across styles.

### 8.10 Loudness-aware dips (phone: `LevelMeter.kt` + `OnAir.dipFor`)
- **Measuring:** Android's `Visualizer` on audio session 0 (the global output mix) measures peak and RMS. That
  needs the `RECORD_AUDIO` permission; nothing is recorded.
- **Deciding:** just before a drop-in, the app averages 2s of output.
  - **≤ −50 dB** (a fade-out, a soft intro): no dip.
  - **≥ −42 dB:** the usual dip.
  - **In between:** Android's dip has one fixed depth, so it dips. Spotify-volume mode scales proportionally.
- **Calibration** was done from listening sessions: the first guesses were too generous, and choruses read
  −41 to −46 dB.

### 8.11 Spotify auth
- **PC (`spotify_client.py`):**
  - spotipy's PKCE login, wrapped (`_ShowSafePKCE`) so a token refresh has a 15s timeout and retries, and a dead
    login raises `SpotifyLoginExpired` instead of opening a browser mid-show.
  - 429 responses are not auto-retried (that would block the loop).
- **Phone (`SpotifyAuth.kt`):**
  1. PKCE: a random verifier, and its SHA-256 as the `code_challenge`.
  2. A **loopback HTTP server** on `127.0.0.1:8888` catches the redirect; a Custom Tab shows Spotify's login.
  3. Code → tokens; the refresh token is stored in SharedPreferences.
  4. A refresh lock stops two coroutines refreshing at once.

### 8.12 Settings as a draft (phone)
- **Draft editing:** the Settings screen edits **a copy** (`RJSettings.draft()`, a separate prefs file).
  **Save** copies it over the real settings; **Back** discards it. That prevents accidental slider changes.
- **When changes apply:** most settings are read fresh at each use, so they apply from the next moment. Host and
  director apply from the next show.

---

### 8.13 Keeping the RJ sounding natural (Nov 11–13 fixes)
These came from listening sessions; each is a rule in code or in the prompts, on both PC and phone.

| Problem heard | Fix |
|---|---|
| Lines about the song itself ("4 scandalous in a row", "the part with many 'right'") | A rule in every persona: lyrics are for timing only, never counted, narrated or quoted. Angles carry a type (fact, story, listener, life, era, tease, callback, title_play); code allows no type twice in a row and a title play once in 5 (the schema's enum leaves the others out). A drop-in that repeats 4+ words from the lyrics gets one rewrite (`quotes_lyrics`). |
| The dip as deep over an instrumental intro as over singing | `lyrics.singing_between` checks who's singing under the RJ; no singing → Spotify only to 90% (`INSTRUMENTAL_DUCK` / `INSTRUMENTAL_LEVEL`). The phone uses Spotify's own volume for it (Android's duck has one, deeper, depth). Built in, no setting. |
| The director thought the host had "just dropped in over this song" (it was the song before) | Its memory lines say which song got what: `- A: drop-in (one-liner) (then B)`, explained in the prompt. |
| Verbal tics ("takes its sweet time" in three intros) | `repeated_phrases()`: three-word phrases in two or more of the last 10 lines (not mostly common words, not the station name or taglines) are listed for the next line to avoid. |
| A drop-in with no dip: the phone's loudness meter read -96 dB (its silence value) | At -80 dB or below while music plays, the meter has lost the output: usual dip, meter restarted. |
| Silence on trance and electronic playlists (no lyrics, so no drop-ins and only pause-and-talk links) | Instrumental tracks (below). |

**Instrumental tracks.** Each lyrics lookup records a kind next to the cached lyrics (`<id>.kind`: synced, plain,
instrumental, none), using LRCLIB's `instrumental` flag. `lyrics.instrumental(track, before, after)` says a track is
instrumental if LRCLIB marks it, or, for a track LRCLIB doesn't know, if at least 3 of the 3 songs before and 3 after
have a known kind and two thirds or more of those are instrumental. Then drop-ins are possible (a stretch well into
the track, light dip) and a talk break into it runs over the beat instead of pausing. Anything it can't tell about
keeps regular talk breaks. On a 30-track trance playlist: 10 marked, 2 guessed, 18 regular.

## 9. Concurrency model

**PC (threads):**

```
main thread:  poll loop ──────────────────────────────────────────────▶
                 │ submit                    │ future.done()?
worker (1):      └─▶ [Claude + Kokoro job] ──┘   (one at a time: CPU-bound TTS, no contention)
prefetcher (1):  lyrics fetches for the next song (network only)
audio:           sounddevice plays in its own callback thread (voice.start is non-blocking)
```

**Phone (coroutines):**

```
RJService scope
 └─ OnAir.run()  (supervisorScope: one failed child doesn't kill the show)
     ├─ poll loop (delay 250 ms–2 s)
     ├─ async: idents voiced at startup
     ├─ async: director decision        → awaited by the loop when complete
     ├─ async: planDropIn / prepareTalkBreak / prepareIdent  → Deferred, checked with isCompleted
     ├─ async: news bulletin (a song ahead)
     └─ background scope: quick position checks that may finish unwatched
RJVoice: Mutex → one synth at a time (the native engine)
Playing: AudioTrack (static buffer) + audio focus listener on the main thread
```

**Cancellation is the important part.** When the song changes, the loop **cancels** the old jobs
(`planJob?.cancel()`). In Python, the result of an outdated future is simply ignored.

---

## 10. Configuration: where every setting lives

| Kind of setting | Where | Examples |
|---|---|---|
| Secrets | `.env` (git-ignored; the phone build reads it into `BuildConfig`) | `ANTHROPIC_API_KEY`, `SPOTIFY_CLIENT_ID` |
| Per-host voice and model | `.env` | `RJ_HIPHOP_VOICE=am_adam`, `RJ_HIPHOP_VOICE_PITCH=0.90`, `RJ_MODEL` |
| Station rates and format mix (developer's choice) | `rj/station.py` / `Station.kt` | `FORMAT_MIX`, `TIME_CHECK_EVERY`, `NEWS_EVERY` |
| Timing constants | top of `phase4.py`, `phase3.py`, the `OnAir.kt` companion | `IDENT_OVER_A_S`, `SETTLE_IN_S`, `PAUSE_GUARD` |
| Hosts and personas | `rj/hosts.py`, `rj/prompts.py` (+ Kotlin mirrors) | idents, taglines, `PERSONALITIES` |
| User tunables (phone) | Settings screen → SharedPreferences | host, voice speed and boost, dips, model, news, weather city |
| Generated assets | `audio/jingles/`, `audio/news/` (committed; packed into the APK) | `neon_bounce.wav` |
| Caches | `cache/lyrics/` (PC), app files (phone) | lyrics JSON, voiced idents |
| Models | `models/` (PC, git-ignored), `/sdcard/Android/data/…/files/kokoro/` (phone) | Kokoro ONNX + voices |

---

## 11. Failure modes and how they're handled

| What goes wrong | Handling |
|---|---|
| The user skips a song mid-preparation | Song change → cancel jobs, start over; a late talk break whose song B is now playing runs at the top of song B |
| Spotify moves on early (Crossfade/Automix) | `on_air` notices, pauses song B, finishes talking, restarts B from 0:00 |
| Spotify drops the device after a long pause (404) | Transfer playback and retry → press the media key (phone) |
| A slow network at the last moment | `quickPlayback` gives up after 1.5s; time from the last reading |
| No timed lyrics / no drop-in spot | The drop-in becomes a talk break; a talk break becomes a normal link |
| Claude refuses or fails | Server-side fallback model; scripted fallback link; director → `clock.next()` |
| Junk in the LLM output (`}`, `</br>`, field names) | `clean()` before voicing |
| A line too long for its drop-in moment | `fit_drop_in` moves it earlier; abandoned if it would hit the song's end |
| The phone too slow to prepare in time | Lead times (2 min, a song for news); the feasibility filter; skip the moment if not ready |
| The volume left low after a crash (PC) | `Volume.restore()` in `finally` |
| The Spotify login expires | PC: `SpotifyLoginExpired` (no surprise browser); phone: `SpotifySessionExpired` → log in again |
| Feeds or search fail (news) | Each source is optional; no items → no bulletin (the song goes straight) |

---

## 12. Testing and the dry-run tools

Most of the testing was **listening sessions** plus **dry runs**: scripts that exercise one part without playing
anything:

| Tool | Checks |
|---|---|
| `plan_dropins.py [--from N]` | Drop-in picks over a whole playlist, with timing verdicts |
| `simulate_director.py [--lines] [--limit N] [--host X] [--queue]` | The real `Director` over a playlist: each brief (moment, length, entry, angle, extra drop-in) and, with `--lines`, the line each produces; then the mix of moments, lengths and entries |
| `simulate_news.py [--voice]` | News fetching, the writer, fact use, assembled bulletins |
| `preview_persona.py --host X` | Six links for a persona (tone, tics, facts) |
| `voice_audition.py --set X` | Candidate voices for a host |
| `tts_lightweight.py` | fp32 vs fp16 vs int8: speed, memory, tone and hiss |
| `phase4.py --jump` / the phone's test mode | Jumps straight to each moment in a real show |
| `make_parity.py` + `ShowLogicTest.kt` | Unit tests: the phone matches answers from the PC code (lyrics excerpts and song shapes, singing checks, break sizing, drop-in windows, line cleanup, quote and phrase checks), plus the length rules, the instrumental guess and a live lyrics + Claude test |
| Debug broadcasts (phone) | `adb shell am broadcast -a com.example.spotifyrj.TEST_DROPIN` / `TEST_NEWS` |

The phone logs everything under the tag `SpotifyRJ`. The listening sessions were followed with `adb logcat`.

---

## 13. Design decisions and trade-offs (interview talking points)

1. **Control the player rather than replace it.**
   - *Why:* DRM blocks the audio, and building a player is out of scope.
   - *Cost:* the timing is indirect (polling, network delay), so all the timing machinery exists.
2. **Local TTS (Kokoro) rather than cloud TTS.**
   - *Why:* free, private, learnable.
   - *Cost:* the CPU load on the phone (0.42× real time), hence the lead times and one engine.
3. **Prepare ahead rather than stream.**
   - *Why:* simpler and robust. Timing needs the line's real length, which you only know after voicing.
   - *Cost:* the time checks get stale, fixed by writing for the air time.
   - *Later: a whole song ahead.* Writing and voicing are the slow part, so the next song's lines are made
     while this one plays. The cost: wasted work when the song changes, and a subtle bug class. Spotify sometimes
     plays another copy than its queue showed, so "is this the song I prepared for?" needs a title, artist and
     length match, and a dropped line must leave the host's memory, or the director thinks it was said ("Two West
     End Girls in one night").
4. **Code for rules, LLM for creativity.** Pet names, swearing, time rounding, the director's feasibility and the
   news dates all moved from the prompt into code after the prompt-only versions failed in tests.
5. **A hybrid director** (clock quota + LLM placement) rather than free LLM choice. The free choice
   over-talked: 18 of 19 handovers. Later it got more say (length, angle, entry, a second moment), each with a
   guardrail in code: left free, it picked 12 short breaks in a row, and declined the second moment every time
   when told "don't overdo it".
6. **Timed lyrics as a structure signal**, because the audio analysis was closed. The cost: songs without synced lyrics
   get no drop-in and no hit-the-post timing, and fall back gracefully to a talk break or a normal link.
7. **A shuffle bag rather than random choice:** an exact mix and no streaks.
8. **Two implementations rather than one shared core.** Python for speed of experimenting, Kotlin for a native
   background app. The cost is mirroring prompts and logic by hand.
9. **int8 quantization measured, then rejected on the phone:** it saved memory but was 2.6–4.1× slower on this
   CPU. Optimizations must be measured on the target device.
10. **Synthesized jingles rather than samples or a music model:** no licences, no big installs, tuned by ear.
11. **A Sonnet vs Opus trade-off:** Sonnet for cost and latency; Opus made fewer trivia slips, and the JSON-fragment leaks were
    only ever seen with Sonnet.

---

## 14. Likely interview questions, with answers

**"Walk me through what happens when a song is about to end."**
1. The loop polls Spotify and sees the song has ~45s left (2 min on the phone). This song's ending was assigned a
   talk break at song start, by the format clock or the director.
2. A background job reads the queue for the next song and fetches its timed lyrics. That tells us its vocals
   start at, say, 8s.
3. The job asks Claude for a line sized to about 10s + 8s, in the host's persona, with code-decided extras: the
   time check, the station ID, and recent lines to avoid.
4. Kokoro voices it, and we measure its real length (say 14s). So we start 14 − 8 = 6s before song A ends.
5. The loop waits for that point and plays the voice with Spotify ducked. Song A ends, song B starts by itself,
   and the last word lands on B's first vocal.

**"How do you handle latency?"**
By never doing work at the moment it's needed:
- **Prepare ahead:** every line is written and voiced in advance; the lead time is per device, from measured
  real-time factors.
- **Keep the loop free:** the poll loop never blocks; slow work runs on a background worker (PC) or coroutines
  (phone).
- **Distrust slow readings:** a position check slower than 1.5s is ignored.
- **Learn the delay:** the latency of starting the next song is measured and compensated.

**"Why not stream the TTS?"**
The timing needs the **total length** before starting. To hit the post, the start time is `speech − intro`.
Streaming would cut time-to-first-audio, but we're never waiting on audio at the moment it's needed anyway.

**"How do you stop the LLM from going off the rails?"**
- **Rules in code:** anything with a rule is decided in code and passed as a per-request instruction (or used to
  limit the JSON enum).
- **Structured output:** JSON schemas where structure matters.
- **Cleaning:** every line is cleaned before voicing.
- **Facts from fetched data only:** for news, dates are checked in code.
- **Fallbacks:** server-side model fallbacks for refusals, and a scripted fallback line.
- **Verified in previews:** "please" appeared in 6 of 6 lines, fixed with one rule, then re-tested.

**"What was the hardest bug?"**
Some good candidates:
- **Spotify dropping the phone** as its active player after a minute-long news pause. Fixed with a media-key
  fallback that talks to the local app directly.
- **Stale time checks:** lines were written 2 minutes before airing. Fixed by computing the air time and rounding
  in code.
- **A misreported search tool:** web search news came back empty because Claude couldn't see the results' page
  ages. Fixed by dating stories in code from the raw results.

**"How did you decide int8 vs fp32?"**
- **Measured on the PC:** speed, memory, and audio quality with timing-independent measures (average spectrum and
  high-frequency energy).
- **Listened:** the user confirmed int8 sounded the same.
- **Tested on the phone,** where it was 2.6–4.1× *slower*, because that ARM CPU lacks fast int8 instructions.
  Switched back. Memory went down, but latency mattered more.

**"How would you scale this to many users?"**
The blocker is product, not technical:
- **Spotify:** limits third-party apps (25 users in development mode), and its policy forbids overlapping its
  audio.
- **Technically:** move writing and voicing to a backend (the keys can't live in an APK), use a hosted TTS or
  always-on TTS servers, authenticate per user, rate-limit, and add prompt caching to cut the Claude cost.

**"What would you improve?"**
- A single shared prompt and config source for both platforms.
- Prompt caching.
- Streaming TTS for faster talk breaks.
- The PC as a voice server for the phone.
- An eval set for line quality (tics, facts, length) to make prompt changes measurable.

---

## 15. Glossary

| Term | Meaning |
|---|---|
| **RJ** | Radio jockey (the host) |
| **Moment / kind** | What a song's ending gets: straight, station ID, talk break, drop-in, news |
| **Format clock** | The shuffle bag that sets the mix of moments per 10 songs |
| **Hitting the post** | Finishing the talk exactly as the next song's vocals start |
| **Drop-in** | A short line over a hook near the end of a song, with the music dipped |
| **Ident / station ID** | A short "you're listening to…" line, or a jingle |
| **Ducking / dip** | Lowering the music under the voice |
| **Swell** | Bringing the next song up from low volume to full |
| **Switch** | Code name for a prepared handover (talk break, ident, jingle, news) |
| **Lead time** | How long before a moment its preparation starts |
| **RTF (real-time factor)** | Audio length ÷ time to generate it (phone: ~0.42×) |
| **Style vector** | Kokoro's voice representation; blends are weighted averages |
| **PKCE** | The OAuth flow for apps without a secret: a verifier plus its hash |
| **Audio focus** | Android's mechanism for apps to share audio; "may duck" lowers others |
| **Feasibility filter** | Code that removes moments that can't be delivered in time, before the director picks |
| **Program director** | The LLM that places moments by looking at the songs |
