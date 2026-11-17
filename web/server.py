"""The AI RJ web demo's backend: "the station".

The browser is the radio: it plays the songs, runs the show loop (format clock moments, timing, dips, jump mode)
and asks this server for what only the station can make: the program director's decision for a song, and the
RJ's voiced lines (drop-ins, talk breaks, station idents and jingles). Everything here reuses the same code as the
PC show (rj/ and phase4.py), so the persona, the director's rules and the timing maths are identical.

Run locally:
    .venv/Scripts/python -m uvicorn web.server:app --port 8080
Environment:
    ANTHROPIC_API_KEY      Claude key (required)
    RJ_DEMO_MODEL          Claude model for the demo (default claude-sonnet-5-5)
    RJ_DEMO_MUSIC          folder with the songs (default demo/music) and RJ_DEMO_SONGS their list (demo/songs.json)
    RJ_DEMO_SHOWS_PER_DAY  shows allowed per day, all visitors together (default 40)
    RJ_DEMO_SHOWS_PER_IP   shows allowed per visitor per day (default 6)
    RJ_DEMO_ORIGINS        allowed web page origins, comma-separated (default: any)
    RJ_DEMO_OPENERS        the first song's moments, made ahead by web/make_openers.py (default demo/openers)
"""

import io
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()
# The demo runs every host on one model (Sonnet by default), set before rj.hosts reads the environment.
MODEL = os.environ.get("RJ_DEMO_MODEL", "claude-sonnet-5-5")
for key in ("RJ_MODEL", "RJ_ROCK_MODEL", "RJ_POP_MODEL", "RJ_HIPHOP_MODEL"):
    os.environ[key] = MODEL

import soundfile as sf  # noqa: E402
from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, Response  # noqa: E402
from kokoro_onnx import Kokoro  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import phase4  # noqa: E402
from rj import hosts, lyrics  # noqa: E402
from rj.director import TITLE_PLAY_EVERY, Director  # noqa: E402
from rj.format_clock import FormatClock, Lengths  # noqa: E402
from rj.voice import MODEL_DIR, RJVoice  # noqa: E402
from rj.writer import RJWriter  # noqa: E402

MUSIC_DIR = os.environ.get("RJ_DEMO_MUSIC", "demo/music")
SONGS_FILE = os.environ.get("RJ_DEMO_SONGS", "demo/songs.json")
SHOWS_PER_DAY = int(os.environ.get("RJ_DEMO_SHOWS_PER_DAY", "40"))
SHOWS_PER_IP = int(os.environ.get("RJ_DEMO_SHOWS_PER_IP", "6"))
CALLS_PER_SHOW = 80  # decisions + voiced moments in one show (10 songs need ~30); stops a runaway client
SHOW_TTL_S = 3 * 3600  # a show's state is kept this long after it starts
HOST_KEYS = ("pop", "rock", "hiphop")  # Roxy (default), Mike, Big Smoke: the picker shows them in this order
if os.environ.get("RJ_LYRICS_CACHE"):
    lyrics.CACHE_DIR = os.environ["RJ_LYRICS_CACHE"]

app = FastAPI(title="AI RJ demo")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("RJ_DEMO_ORIGINS", "*").split(","),
                   allow_methods=["GET", "POST"], allow_headers=["*"])


# ── The songs ─────────────────────────────────────────────────────────────────

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _load_songs() -> dict[str, dict]:
    """The playlist as Spotify-shaped track dicts (what rj/ and phase4 expect), by id."""
    songs = {}
    for s in json.load(open(SONGS_FILE, encoding="utf-8")):
        path = os.path.join(MUSIC_DIR, s["file"])
        seconds = sf.info(path).duration
        track = {
            # The length is part of the id: another version of a song (Despacito's 4:41 video cut vs the 3:48
            # single) must never share cached lyric timings.
            "id": _slug(f'{s["artist"]} {s["title"]} {int(seconds)}'), "type": "track", "name": s["title"],
            "artists": [{"name": s["artist"]}] + [{"name": f} for f in s.get("featuring", [])],
            "album": {"name": s["album"], "release_date": s["year"]},
            "duration_ms": int(seconds * 1000), "file": path,
        }
        songs[track["id"]] = track
    return songs


SONGS = _load_songs()


def _song(song_id: str | None) -> dict | None:
    if song_id is None:
        return None
    if song_id not in SONGS:
        raise HTTPException(404, f"no song {song_id}")
    return SONGS[song_id]


def _warm_lyrics() -> None:
    """Timed lyrics (and kinds) for every song, cached on disk: looked up once, ever."""
    for t in SONGS.values():
        lyrics.fetch(t["name"], t["artists"][0]["name"], t["album"]["name"], t["duration_ms"] / 1000, t["id"])


# ── The voice: one Kokoro model shared by the three hosts, one line at a time ─

_voice_lock = threading.Lock()
_kokoro: Kokoro | None = None
_voices: dict[str, RJVoice] = {}


class _SharedVoice(RJVoice):
    def synth(self, text: str):
        with _voice_lock:  # the model isn't safe to run twice at once
            return super().synth(text)


def voice_for(host_key: str) -> RJVoice:
    global _kokoro
    with _voice_lock:
        if _kokoro is None:
            model = os.environ.get("RJ_KOKORO_MODEL", "kokoro-v1.0.onnx")
            _kokoro = Kokoro(f"{MODEL_DIR}/{model}", f"{MODEL_DIR}/voices-v1.0.bin")
        if host_key not in _voices:
            h = hosts.get(host_key)
            _voices[host_key] = _SharedVoice(h.voice, h.voice_speed, h.voice_pitch, kokoro=_kokoro)
    return _voices[host_key]


# ── Clips: voiced audio the browser fetches by id ─────────────────────────────

_clips: dict[str, bytes] = {}
_clip_order: list[str] = []
MAX_CLIPS = 600


def _keep(mp3: bytes, seconds: float) -> dict:
    """Keep an MP3 clip for the browser; {"url", "seconds"}."""
    cid = secrets.token_urlsafe(12)
    _clips[cid] = mp3
    _clip_order.append(cid)
    while len(_clip_order) > MAX_CLIPS:
        _clips.pop(_clip_order.pop(0), None)
    return {"url": f"/api/clip/{cid}", "seconds": round(seconds, 3)}


def _store(audio, sr: int) -> dict:
    """Encode a clip as MP3 and keep it for the browser; {"url", "seconds"}."""
    buf = io.BytesIO()
    sf.write(buf, audio, sr, format="MP3")
    frames = len(audio) if getattr(audio, "ndim", 1) == 1 else audio.shape[0]
    return _keep(buf.getvalue(), frames / sr)


# ── Openers: the first song's moments, made ahead (web/make_openers.py) ───────
# Any song can come first (the playlist shuffles), so there's one per host and song: the director's brief (a
# drop-in, or a station ID with a drop-in before it, so nothing depends on which song follows) and the voiced
# drop-in. The show then starts with its first moment ready instead of waiting on Claude and the voice.

OPENERS_DIR = os.environ.get("RJ_DEMO_OPENERS", "demo/openers")


def _load_openers() -> dict[tuple[str, str], tuple[dict, bytes]]:
    out = {}
    for host_key in HOST_KEYS:
        folder = os.path.join(OPENERS_DIR, host_key)
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            song_id = name[:-5]
            mp3 = os.path.join(folder, song_id + ".mp3")
            if name.endswith(".json") and song_id in SONGS and os.path.exists(mp3):
                out[(host_key, song_id)] = (json.load(open(os.path.join(folder, name), encoding="utf-8")),
                                            open(mp3, "rb").read())
    return out


OPENERS = _load_openers()


def _adopt_brief(director: Director, track: dict, queue: list[dict], brief: dict) -> dict:
    """Take a brief made ahead as this show's decision: the same bookkeeping as Director.decide."""
    brief = json.loads(json.dumps(brief))
    director.clock.take(brief["kind"])
    director.lengths.note(brief["length"], brief["kind"])
    director.played = (director.played + [track["id"]])[-lyrics.NEIGHBOURS:]
    director.last_extra = bool(brief.get("extra"))
    director.angle_types = (director.angle_types + brief.get("angle_types", []))[-TITLE_PLAY_EVERY:]
    director._remember(track, queue[0] if queue else None, brief)
    return brief


_idents: dict[str, dict] = {}  # per host: voiced idents and jingles, made once


_idents_lock = threading.Lock()  # a show starting mid warm-up waits for these instead of voicing them again


def station_audio(host_key: str) -> dict:
    with _idents_lock:
        if host_key not in _idents:
            h = hosts.get(host_key)
            voice = voice_for(host_key)
            idents = [{"line": text, **_store(*voice.synth(text))} for text in h.station.idents]
            jingles = [{"name": j["line"], **_store(j["audio"], j["sr"])} for j in phase4.load_jingles(h)]
            _idents[host_key] = {"idents": idents, "jingles": jingles}
        return _idents[host_key]


# ── Shows: one per visitor session ────────────────────────────────────────────

@dataclass
class Show:
    host_key: str
    writer: RJWriter
    director: Director
    started: float = field(default_factory=time.time)
    calls: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    opener: tuple[str, dict, bytes] | None = None  # (song id, opener, its MP3) once the first song takes one


_shows: dict[str, Show] = {}
_day_counts: dict[str, int] = {}  # "YYYY-MM-DD" and "YYYY-MM-DD ip" -> shows started


def _show(sid: str) -> Show:
    show = _shows.get(sid)
    if show is None or time.time() - show.started > SHOW_TTL_S:
        raise HTTPException(404, "This show has ended. Start a new one.")
    show.calls += 1
    if show.calls > CALLS_PER_SHOW:
        raise HTTPException(429, "This show has used up its airtime. Start a new one.")
    return show


def _visitor(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


# ── API ────────────────────────────────────────────────────────────────────────

@app.get("/api/health")
def health():
    return {"ok": True, "voice_loaded": _kokoro is not None, "model": MODEL}


@app.post("/api/warm")
def warm():
    """The page calls this when it opens: load the voice and the lyrics before anyone presses play."""
    voice_for("pop")
    _warm_lyrics()
    # Roxy's idents (the default host), made inside the request: Cloud Run gives a server CPU only while it
    # answers one, so a background thread here would crawl (the first show then waited over a minute).
    station_audio("pop")
    return {"ok": True}


@app.get("/api/hosts")
def host_list():
    out = []
    for key in HOST_KEYS:
        h = hosts.get(key)
        s = h.station
        out.append({"key": key, "name": h.rj_name, "station": s.name, "frequency": s.frequency, "format": s.format,
                    "tagline": s.taglines[0] if s.taglines else ""})
    return out


@app.get("/api/songs")
def song_list():
    return [{"id": t["id"], "title": t["name"], "artist": t["artists"][0]["name"],
             "featuring": [a["name"] for a in t["artists"][1:]], "album": t["album"]["name"],
             "year": t["album"]["release_date"], "duration": t["duration_ms"] / 1000,
             "kind": lyrics.kind(t["id"]), "url": f"/api/songs/{t['id']}/audio"} for t in SONGS.values()]


@app.get("/api/songs/{song_id}/audio")
def song_audio(song_id: str):
    return FileResponse(_song(song_id)["file"], media_type="audio/mpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/clip/{cid}")
def clip(cid: str):
    data = _clips.get(cid)
    if data is None:
        raise HTTPException(404, "clip expired")
    return Response(data, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=10800"})


class StartShow(BaseModel):
    host: str = "pop"
    utc_offset_min: int = 0  # the visitor's clock: minutes ahead of UTC


@app.post("/api/show")
def start_show(req: StartShow, request: Request):
    if req.host not in HOST_KEYS:
        raise HTTPException(400, "unknown host")
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    who = f"{day} {_visitor(request)}"
    if _day_counts.get(day, 0) >= SHOWS_PER_DAY:
        raise HTTPException(429, "The station has had a busy day: today's shows are used up. Please try again tomorrow.")
    if _day_counts.get(who, 0) >= SHOWS_PER_IP:
        raise HTTPException(429, "You've run today's shows from here. Please try again tomorrow.")
    _day_counts[day] = _day_counts.get(day, 0) + 1
    _day_counts[who] = _day_counts.get(who, 0) + 1
    for sid in [s for s, show in _shows.items() if time.time() - show.started > SHOW_TTL_S]:
        _shows.pop(sid, None)

    host = hosts.get(req.host)
    writer = RJWriter(host)
    offset = timedelta(minutes=req.utc_offset_min)
    writer.now = lambda: datetime.now(timezone.utc).replace(tzinfo=None) + offset  # the listener's time of day
    director = Director(writer, FormatClock(), Lengths(), min_talk_break_s=phase4.DIRECTOR_MIN_TALK_BREAK_S,
                        min_drop_in_s=phase4.DIRECTOR_MIN_DROP_IN_S)
    sid = secrets.token_urlsafe(16)
    _shows[sid] = Show(req.host, writer, director)
    return {"sid": sid, "host": req.host, "model": MODEL, **station_audio(req.host)}


class Decide(BaseModel):
    song_id: str
    queue: list[str]  # ids of the songs after it, in order
    progress: float = 0.0  # where the song is now; negative = it starts that far from now (decided ahead)


@app.post("/api/show/{sid}/decide")
def decide(sid: str, req: Decide):
    """The program director's brief for a song: the moment, length, angle, entry, maybe a second moment."""
    show = _show(sid)
    track, queue = _song(req.song_id), [_song(i) for i in req.queue]
    with show.lock:
        opener = OPENERS.get((show.host_key, req.song_id))
        if opener and req.progress <= 0 and not show.director.history and not show.writer.history:
            show.opener = (req.song_id, *opener)
            return _adopt_brief(show.director, track, queue, opener[0]["brief"])
        return show.director.decide(track, queue, req.progress)


class DropIn(BaseModel):
    song_id: str
    progress: float
    length: str = "short"
    angle: str | None = None
    after_id: str | None = None
    before_break: bool = False
    played: list[str] = []
    after_ids: list[str] = []


@app.post("/api/show/{sid}/drop_in")
def drop_in(sid: str, req: DropIn):
    """A voiced drop-in: where in the song (seconds), the line, and the audio. {"drop_in": false, "reason"} if
    there's no good spot."""
    show = _show(sid)
    if show.opener and show.opener[0] == req.song_id:
        _, opener, mp3 = show.opener
        show.opener = None
        show.writer.history.append(opener["drop"]["line"])
        for key, value in opener["writer"].items():  # the line counts toward the station ID and time check rota
            setattr(show.writer, key, max(getattr(show.writer, key), value))
        return {**opener["drop"], **_keep(mp3, opener["seconds"])}
    plan = phase4.plan_drop_in(None, show.writer, voice_for(show.host_key), _song(req.song_id), req.progress,
                               req.length, req.angle, _song(req.after_id), req.before_break, req.played,
                               req.after_ids)
    if plan.get("drop_in"):
        plan.update(_store(plan.pop("audio"), plan.pop("sr")))
    plan.pop("audio", None)
    plan.pop("sr", None)
    return plan


class TalkBreak(BaseModel):
    song_id: str
    ends_in: float  # seconds until this song ends (so a time check fits when it airs)
    length: str = "standard"
    angle: str | None = None
    entry: str = "over_end"
    upcoming_id: str
    played: list[str] = []
    after_ids: list[str] = []


@app.post("/api/show/{sid}/talk_break")
def talk_break(sid: str, req: TalkBreak):
    """A voiced talk break into the next song, with its timing: start_before_end (seconds before this song ends),
    overlap and pause_song_a (how the next song comes in), intro (where its vocals start), duck (light dip)."""
    show = _show(sid)
    prepared = phase4.prepare_talk_break(None, show.writer, voice_for(show.host_key), _song(req.song_id),
                                         time.monotonic() + req.ends_in, req.length, req.angle, req.entry,
                                         _song(req.upcoming_id), req.played, req.after_ids)
    if not prepared:
        raise HTTPException(500, "couldn't prepare the talk break")
    prepared.update(_store(prepared.pop("audio"), prepared.pop("sr")))
    prepared["landing"] = phase4.talk_break_landing({**prepared, "speech": prepared["seconds"]})
    return prepared


class Dropped(BaseModel):
    lines: list[str] = []
    undecide: bool = False


@app.post("/api/show/{sid}/dropped")
def dropped(sid: str, req: Dropped):
    """The listener reordered or skipped: prepared lines that won't air leave the host's memory, and the director
    forgets its decision for the song that won't play next."""
    show = _show(sid)
    with show.lock:
        for line in req.lines:
            if line in show.writer.history:
                show.writer.history.remove(line)
        if req.undecide:
            show.director.forget_last()
    return {"ok": True}


# ── The web page (local testing; on the internet it's served from GitHub Pages) ─
from fastapi.staticfiles import StaticFiles  # noqa: E402

_STATIC = os.path.join(os.path.dirname(__file__), "static")
if os.path.isdir(_STATIC):
    app.mount("/", StaticFiles(directory=_STATIC, html=True), name="static")
