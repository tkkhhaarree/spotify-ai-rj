"""Phase 4: a radio-style show. Each song ending gets one of four moments, dealt from a
"format clock" (station.FORMAT_MIX, a shuffle bag so the mix holds every 10 songs):

  straight     the next song just starts, no talk
  station_id   a short station ident as one song hands over to the next
  talk_break   the RJ talks over the ending and the next song's intro, timed so his last word
               lands as its vocals start ("hitting the post"; a normal link if we can't tell)

Every talk break and drop-in also gets a length (station.LENGTHS: one-liner, short, standard or long,
3 to 25 seconds): the program director's pick, with an "angle" (what it's about), or a weighted random
one from format_clock.Lengths without the director.
  drop_in      the RJ talks over a closing hook (Claude picks the moment from timed lyrics);
               if there's no good spot in this song, it becomes a talk break

Usage:
    python phase4.py           # play your playlist normally; the RJ follows along
    python phase4.py --jump    # test mode: skip ahead to each moment, then on to the next song
    python phase4.py --host pop  # Roxy on Neon 101.5 (default: --host rock, or RJ_HOST in .env)
    python phase4.py --no-news   # no news bulletins (they're on when the station has its bulletin jingles)
    python phase4.py --director  # program director: Claude picks what each song ending gets (or RJ_DIRECTOR=1)
"""

import concurrent.futures
import glob
import os
import re
import sys
import time

import requests
import spotipy
import soundfile as sf
from dotenv import load_dotenv

import phase3
from phase2 import next_in_queue
from rj import hosts, lyrics, news, station
from rj.director import Director, LABELS as DIRECTOR_LABELS, outro_tail
from rj.format_clock import FormatClock, Lengths
from rj.spotify_client import SpotifyLoginExpired, describe, get_spotify
from rj.voice import RJVoice
from rj.writer import RJWriter, drop_in_window, fit_drop_in, outro_plan, post_total

DROPIN_DUCK = 0.80  # Spotify volume while the RJ talks over a song that's still going (fraction of normal)
DIP_SECONDS = 0.6  # how fast the music dips as he comes in
RISE_SECONDS = 1.5  # how fast it comes back up after his last word
END_MARGIN_S = 10  # a drop-in must finish at least this long before the song ends

MIN_OVER_A_S, MAX_OVER_A_S = 2, 25  # ...whatever his line's real length turns out to be
MAX_INTRO_S = 25  # treat longer instrumental intros as "talk over the first 25 s"
COLD_START_S = 1.0  # cold link: start this long before song A's end (it's paused just before; songs fade out there)
IDENT_OVER_A_S = 3.5  # station ident: start this long before the song ends (songs often fade out at the very end)
# Program director mode: what can be prepared in time on the PC (Claude + Kokoro take a few seconds).
DIRECTOR_MIN_TALK_BREAK_S = 45  # a talk break needs this much of the song left at its start
DIRECTOR_MIN_DROP_IN_S = 25  # a drop-in needs this long to be planned and voiced (from when it's decided)
# News bulletin (rj/news.py): about once every NEWS_EVERY songs, between songs like a jingle.
NEWS_EVERY = 10
NEWS_LEAD_S = 90  # start fetching, writing and voicing it this long before the song ends
NEWS_MIN_LEFT_S = 100  # only give a song the bulletin if this much of it is left when it starts
NEWS_OVER_A_S = 1.5  # the intro jingle starts this long before song A ends (then song A pauses)
NEWS_OVERLAP_S = 1.0  # song B comes in under the outro jingle's ring-out
JINGLE_OVER_A_S = 1.5  # jingle (it's music): start just before song A ends, then song A pauses...
JINGLE_OVERLAP_S = 1.0  # ...and song B comes in under the jingle's last chord as it rings out
JINGLE_GAIN = 0.65  # jingles are mastered loud (about 6 dB above a spoken ident); bring them into line

JUMP_LEAD_S = 8  # --jump: land this long before a drop-in
JUMP_AFTER_S = 8  # --jump: keep listening this long after a drop-in, then skip to the next song
JUMP_TO_END_S = 50  # --jump: for the other moments, skip to this long before the song ends

KIND_LABELS = {
    "straight": "straight into the next song",
    "station_id": "station ID",
    "talk_break": "talk break",
    "drop_in": "drop-in",
    "news": "news bulletin",
}


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {msg}")


_prefetcher = concurrent.futures.ThreadPoolExecutor(max_workers=1)


def prefetch_next(sp) -> None:
    """Fetch (and cache) the next song's timed lyrics in the background, ahead of time."""
    def work():  # the next song, and two more (guessing whether an unknown track is instrumental looks at them)
        for t in [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"][:3]:
            lyrics.fetch(t["name"], t["artists"][0]["name"], t["album"]["name"], t["duration_ms"] / 1000, t["id"])
    _prefetcher.submit(work)


# ── Preparing each kind of moment (runs in the background) ───────────────────

def prepare_news(sp, writer: RJWriter, voice: RJVoice, host, track: dict, with_weather: bool) -> dict | None:
    """The news bulletin: news + weather -> parts in the host's words -> voiced, wrapped in its jingles."""
    queue = [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
    t0 = time.monotonic()
    seg = news.build_segment(writer, voice, host, [track] + queue, with_weather)
    if not seg:
        return None
    upcoming = queue[0] if queue else None
    return {**seg, "next_id": upcoming["id"] if upcoming else "", "start_before_end": NEWS_OVER_A_S,
            "overlap": NEWS_OVERLAP_S, "pause_song_a": True, "prep_s": time.monotonic() - t0}


def plan_drop_in(sp, writer: RJWriter, voice: RJVoice, track: dict, progress: float = 0.0,
                 length: str = "short", angle: str | None = None, after: dict | None = None,
                 before_break: bool = False, played: list[str] = (), after_ids: list[str] | None = None) -> dict:
    """Timed lyrics → Claude's pick → voiced line, [length] long, about [angle] (the director's idea).
    [progress]: where the song is now; negative = it starts that many seconds from now (prepared ahead).
    [after]: the song after it (default: next in Spotify's queue). [before_break]: the song also has a talk
    break or station ID at its end, so the drop-in finishes well before it."""
    duration = track["duration_ms"] / 1000
    lines, status = lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"], duration, track["id"])
    queue = None
    if after_ids is None or (after is None and sp is not None):  # (no sp: the web demo gives both; last song: no after)
        queue = [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
    after = after or (queue[0] if queue else None)
    after_ids = after_ids if after_ids is not None else [t["id"] for t in queue or []]
    instr = None if lines else lyrics.instrumental(track["id"], list(played), after_ids)  # no vocals: anywhere works
    if not lines and not instr:
        return {"drop_in": False, "reason": status}
    t0 = time.monotonic()
    window = drop_in_window(duration, progress, DIRECTOR_MIN_DROP_IN_S, before_break)
    excerpt = lyrics.excerpt_from(lines, duration, max(window[0] - 20, 0)) if lines else ""
    plan = writer.plan_drop_in(track, after, excerpt, progress_s=progress, length=length,
                              angle=angle, window=window, instrumental=instr)
    plan["plan_s"] = time.monotonic() - t0
    if plan["drop_in"]:
        audio, sr = voice.synth(plan["line"])
        plan.update(audio=audio, sr=sr, speech=len(audio) / sr)
        plan["claude_start"] = plan["start_seconds"]
        plan["start_seconds"], plan["timing_note"] = fit_drop_in(plan, plan["speech"])
        # Nobody singing under him (an instrumental stretch): the music dips only lightly.
        plan["instrumental"] = bool(instr) or not lyrics.singing_between(lines, plan["start_seconds"],
                                                          plan["start_seconds"] + plan["speech"],
                                                          track["name"], track["artists"][0]["name"])
        if plan["start_seconds"] + plan["speech"] > duration - END_MARGIN_S:
            plan["drop_in"] = False
            plan["reason"] = f"line ({plan['speech']:.1f}s) would run too close to the end of the song"
    return plan


def prepare_talk_break(sp, writer: RJWriter, voice: RJVoice, track: dict, song_end: float = 0.0,
                       length: str = "standard", angle: str | None = None, entry: str = "over_end",
                       upcoming: dict | None = None, played: list[str] = (),
                       after_ids: list[str] | None = None) -> dict | None:
    """A switchover link, [length] long, timed to hit the post when we know where the next song's vocals start.
    [song_end]: time.monotonic() when the current song ends (so the time check fits when it airs).
    [angle]: the program director's idea for it. [entry]: where he comes in: "over_end" (the last few seconds
    of this song), "outro" (as the singing ends, over the instrumental outro) or "cold" (after the song ends,
    music paused). [upcoming]: the song it hands over to (default: next in Spotify's queue)."""
    if upcoming is None or after_ids is None:
        queue = [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
        upcoming = upcoming or (queue[0] if queue else None)
        after_ids = [t["id"] for t in queue[1:]] if after_ids is None else after_ids
    if not upcoming:
        return None
    # Instrumental tracks (LRCLIB says so, or a guess from the songs around): talk over the beat, light dip.
    a_instr = lyrics.instrumental(track["id"], list(played), [upcoming["id"], *after_ids])
    b_instr = lyrics.instrumental(upcoming["id"], [*played, track["id"]], after_ids)
    up_lines, _ = lyrics.fetch(upcoming["name"], upcoming["artists"][0]["name"], upcoming["album"]["name"],
                               upcoming["duration_ms"] / 1000, upcoming["id"])
    intro = lyrics.first_vocal(up_lines, upcoming["name"], upcoming["artists"][0]["name"])
    intro_note = None
    if intro is not None and intro >= 1.5:
        intro = min(intro, MAX_INTRO_S)
    elif intro is None and b_instr:
        intro = MAX_INTRO_S  # no vocals to land on: talk over the beat into its start
    else:
        intro_note = "vocals start straight away" if intro is not None else "next song's vocal start unknown"
        intro = None
    tail = None
    if entry == "outro":
        lines, _ = lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"],
                                track["duration_ms"] / 1000, track["id"])
        tail = outro_tail(track, lines)
        if tail is None:
            entry = "over_end"  # can't tell where the singing ends after all
        else:
            length, _ = outro_plan(length, tail, intro)
    t0 = time.monotonic()
    to_end = song_end - time.monotonic()  # seconds until this song ends
    if entry == "cold":
        line = writer.write_link(track, upcoming, length=length, angle=angle, on_air_in_s=to_end, entry="cold")
    elif entry == "outro":
        line = writer.write_link(track, upcoming, intro_s=intro, length=length, angle=angle,
                                 on_air_in_s=to_end - tail, entry="outro", tail_s=tail)
    elif intro is not None:
        total = post_total(length, intro)
        over_a = max(total - intro, MIN_OVER_A_S) if total is not None else MIN_OVER_A_S
        line = writer.write_link(track, upcoming, intro_s=intro, length=length, angle=angle,
                                 on_air_in_s=to_end - over_a, next_instrumental=bool(b_instr) and intro == MAX_INTRO_S)
    else:
        line = writer.write_link(track, upcoming, length=length, angle=angle,
                                 on_air_in_s=to_end - phase3.TALK_OVER)
    audio, sr = voice.synth(line)
    speech = len(audio) / sr
    prepared = {"next_id": upcoming["id"], "next_name": upcoming["name"], "line": line, "audio": audio, "sr": sr,
                "speech": speech, "length": length, "entry": entry, "intro": intro, "prep_s": time.monotonic() - t0,
                "intro_note": intro_note, "a_instr": a_instr, "b_instr": b_instr}
    if entry == "cold":
        # Song A plays out; he starts as it ends (song A is paused under him), song B comes in under his last words.
        prepared["start_before_end"] = COLD_START_S
        prepared["overlap"], prepared["pause_song_a"] = None, True
        prepared["intro"] = None
    elif entry == "outro":
        # Come in as the singing ends. With an intro, song B starts by itself and he lands on its vocals (or
        # stops before them); if his line runs longer than outro + intro, start a little earlier.
        prepared["start_before_end"] = max(tail, speech - intro) if intro is not None else tail
        prepared["overlap"], prepared["pause_song_a"] = (0.0, False) if intro is not None else (None, True)
    elif intro is not None:
        # Start so he finishes `intro` seconds after this song ends: song B starts by itself at the
        # end of song A, and its vocals come in just as he stops.
        prepared["start_before_end"] = min(max(speech - intro, MIN_OVER_A_S), MAX_OVER_A_S)
        prepared["overlap"], prepared["pause_song_a"] = 0.0, False
    else:
        prepared["start_before_end"] = phase3.TALK_OVER
        prepared["overlap"], prepared["pause_song_a"] = None, True  # phase-3 behaviour
    # A light dip when nobody's singing under him: song A's last stretch has no vocals, and he finishes by the
    # next song's vocals (it starts by itself under him). Normal and cold links keep the usual behaviour.
    if not prepared["pause_song_a"]:
        duration = track["duration_ms"] / 1000
        lines, _ = lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"], duration, track["id"])
        over_a = bool(a_instr) or not lyrics.singing_between(lines, duration - prepared["start_before_end"], duration,
                                                             track["name"], track["artists"][0]["name"])
        into_b = speech - prepared["start_before_end"]
        if over_a and (into_b <= 0 or (intro is not None and into_b <= intro + 1)):
            prepared["duck"] = phase3.INSTRUMENTAL_DUCK
    return prepared


def talk_break_landing(s: dict) -> str:
    """Where a prepared talk break actually ends, from its real numbers (for the log)."""
    if s["entry"] == "cold":
        return "cold link after the song ends"
    way_in = "comes in over the outro, " if s["entry"] == "outro" else ""
    if not s["pause_song_a"] or s.get("intro"):
        into_b = s["speech"] - s["start_before_end"]  # seconds into the next song when he stops
        if into_b <= 0:
            return f"{way_in}finishes {-into_b:.1f}s before the song ends"
        if s.get("intro"):
            if abs(into_b - s["intro"]) <= 2.5:
                return f"{way_in}hits the post: next song's vocals at {s['intro']:.1f}s"
            if into_b < s["intro"]:
                return f"{way_in}stops {s['intro'] - into_b:.1f}s before the next song's vocals (intro plays on)"
            return f"{way_in}runs {into_b - s['intro']:.1f}s over the next song's vocals"
    return f"{way_in}normal link ({s.get('intro_note') or 'next song starts under his last words'})"


def load_jingles(host) -> list[dict]:
    """The station's jingles (audio/jingles/<station>_*.wav, made by `jingle.py --use`), if it has any."""
    slug = host.station.name.lower().replace(" ", "_")
    jingles = []
    for path in sorted(glob.glob(f"audio/jingles/{slug}_*.wav")):
        audio, sr = sf.read(path, dtype="float32")
        jingles.append({"line": f"[jingle: {os.path.basename(path)[:-4]}]", "audio": audio * JINGLE_GAIN, "sr": sr})
    return jingles


def prepare_ident(sp, idents: list[dict], jingles: list[dict], count: int) -> dict:
    """A spoken ident over the end of the song, or (one in station.JINGLE_EVERY) a jingle in between songs."""
    upcoming = next_in_queue(sp)
    next_id = upcoming["id"] if upcoming else ""
    if jingles and count % station.JINGLE_EVERY == station.JINGLE_EVERY - 1:
        jingle = jingles[(count // station.JINGLE_EVERY) % len(jingles)]
        return {**jingle, "next_id": next_id, "start_before_end": JINGLE_OVER_A_S,
                "overlap": JINGLE_OVERLAP_S, "pause_song_a": True}
    spoken = count - count // station.JINGLE_EVERY if jingles else count  # spoken idents so far
    ident = idents[spoken % len(idents)]
    return {**ident, "next_id": next_id, "start_before_end": IDENT_OVER_A_S,
            "overlap": 0.0, "pause_song_a": False}


# ── Running the moments ──────────────────────────────────────────────────────

def drop_in(sp, voice: RJVoice, plan: dict, playback: dict) -> None:
    """Dip the music, say the line over the song, bring the music back up (only lightly if nobody's singing)."""
    volume = phase3.Volume(sp, playback["device"].get("volume_percent"))
    try:
        volume.fade(phase3.INSTRUMENTAL_DUCK if plan.get("instrumental") else DROPIN_DUCK, seconds=DIP_SECONDS, steps=3)
        print(f"\n🎙️  RJ (over the song): {plan['line']}\n")
        length = voice.start(plan["audio"], plan["sr"])
        time.sleep(length)
        volume.fade(1.0, seconds=RISE_SECONDS, steps=6)
    finally:
        volume.restore()


class _Tee:
    """Everything the show prints also goes to a log file (logs/show-<date>.log), to read back after a run."""

    def __init__(self, stream, path: str):
        self.stream = stream
        self.file = open(path, "a", encoding="utf-8", buffering=1)

    def write(self, text: str) -> int:
        self.file.write(text)
        return self.stream.write(text)

    def flush(self) -> None:
        self.file.flush()
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True, errors="replace")
    os.makedirs("logs", exist_ok=True)
    log_path = f"logs/show-{time.strftime('%Y-%m-%d')}.log"
    sys.stdout = _Tee(sys.stdout, log_path)
    print(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  {' '.join(sys.argv)}  (log: {log_path}) =====")
    load_dotenv()
    jump = "--jump" in sys.argv
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    sp = get_spotify()
    writer = RJWriter(host)
    print(f"Loading voice for {host.rj_name} on {host.station.name} {host.station.frequency}...")
    voice = RJVoice(host.voice, host.voice_speed, host.voice_pitch)
    idents = []
    for text in host.station.idents:
        audio, sr = voice.synth(text)
        idents.append({"line": text, "audio": audio, "sr": sr})
    jingles = load_jingles(host)
    if jingles:
        log(f"{len(jingles)} station jingles (one station ID in {station.JINGLE_EVERY})")
    worker = concurrent.futures.ThreadPoolExecutor(max_workers=1)  # Claude + voice, one job at a time
    clock = FormatClock()
    lengths = Lengths()
    # Program director mode: Claude picks which song gets what (the clock's round still sets the mix).
    director = None
    if "--director" in sys.argv or os.environ.get("RJ_DIRECTOR") == "1":
        director = Director(writer, clock, lengths, min_talk_break_s=DIRECTOR_MIN_TALK_BREAK_S,
                            min_drop_in_s=DIRECTOR_MIN_DROP_IN_S)
    idents_played = 0
    # News bulletins: only if the station has its bulletin jingles (jingle.py --news --use), and not --no-news.
    news_on = "--no-news" not in sys.argv and news.pieces(host) is not None
    songs_since_news, bulletins = 0, 0
    if news_on:
        log(f"News bulletin about once every {NEWS_EVERY} songs (press S to skip anything the RJ says)")
    log("On air" + (" (test mode: jumping ahead to each moment)" if jump else "") + ". Ctrl+C to stop.\n")

    def fresh_brief(track: dict, queue: list[dict], progress: float) -> dict:
        """What [track] gets: the director's brief, or the format clock's pick and a random length."""
        if director:
            return director.decide(track, queue, progress)
        kind = clock.next()
        length = lengths.pick(kind)
        lengths.note(length, kind)
        return {"kind": kind, "length": length, "angle": None, "entry": "over_end" if kind == "talk_break" else None,
                "outro_s": None, "extra": None, "why": None}

    def match_song(a: dict, b: dict) -> str | None:
        """Spotify can play a different copy than the queue showed (Glamorous came on with another id; the queue's
        "Scandalous - U.S. Radio Edit" played as "Scandalous - StarGate Radio Mix", "West End Girls - 2001
        Remaster" as the 2018 one). "same": the same id, or the same title (ignoring " - Radio Edit"-style
        suffixes and brackets), main artist and nearly the same length. "version": another copy or mix of the
        same song with a different length, so other timings (the director's decision still holds; a drop-in or
        an outro entry is planned again). None: a different song."""
        if a["id"] == b["id"]:
            return "same"

        def base(t: dict) -> str:
            return re.sub(r"\s+-\s+.*$|\s*[(\[].*?[)\]]", "", t["name"]).strip().lower()

        if base(a) != base(b) or a["artists"][0]["name"].lower() != b["artists"][0]["name"].lower():
            return None
        return "same" if abs(a["duration_ms"] - b["duration_ms"]) <= 3000 else "version"

    def forget_prepared(future) -> None:
        """A prepared line that won't air: take it out of the host's memory (else the director thinks it was said)."""
        if not future.done() or future.cancelled() or future.exception():
            return
        result = future.result()
        line = result.get("line") if isinstance(result, dict) else None
        if line and line in writer.history:
            writer.history.remove(line)

    def describe_brief(brief: dict) -> str:
        text = DIRECTOR_LABELS[brief["kind"]]
        if brief["length"]:
            text += f", {brief['length'].replace('_', '-')}"
        if brief.get("entry") and brief["entry"] != "over_end":
            text += f", {brief['entry']} entry" + (f" ({brief['outro_s']:.0f}s outro)" if brief.get("outro_s") else "")
        if brief.get("extra"):
            text += f" + a drop-in earlier ({brief['extra']['length'].replace('_', '-')})"
        return text

    def log_brief(brief: dict, prefix: str) -> None:
        if brief.get("why"):
            log(f"{prefix}{describe_brief(brief)} ({brief['why']})")
        if brief.get("angle"):
            log(f"   angle: {brief['angle']}")
        if brief.get("extra") and brief["extra"].get("angle"):
            log(f"   drop-in angle: {brief['extra']['angle']}")

    current_id = None
    kind = None  # what this song's ending gets
    length = angle = None  # how long the RJ talks (station.LENGTHS) and about what (the director's idea)
    entry, outro_s = "over_end", 0.0  # where a talk break comes in (the director's pick), and the outro's length
    plan_future = plan = None  # drop-in
    switch_future = switch = None  # talk break / station ID
    done = False  # this song's moment has happened (or been given up)
    jumped = False
    hold_until = 0.0  # --jump: don't jump within this song before this many seconds in
    hold_next = 0.0  # ...set for the next song after a talk break / ident, to hear its vocals land
    # One ahead: once this song's moment is ready, the next song's is decided and prepared in the background
    # (writing + voicing take the time). {"track", "after", "decide": future, "prep": future | None}.
    ahead = None
    ahead_tried = False  # tried (or decided not to) for the song after this one
    played: list[str] = []  # ids of the last few songs before this one (to guess whether an unknown track is instrumental)
    from_ahead = False  # this song's talk break was prepared during the song before...
    ahead_checked = False  # ...and we've checked the song after it is still the one it was written for
    # A second moment: a drop-in earlier in a song that also gets a talk break or station ID at its end.
    extra = extra_future = extra_plan = None
    extra_done, extra_jumped = True, False

    try:
        while True:
            try:
                playback = sp.current_playback()
                track = playback.get("item") if playback else None
                if not track or track.get("type") != "track" or not playback["is_playing"]:
                    time.sleep(1)
                    continue

                duration = track["duration_ms"] / 1000
                progress = playback["progress_ms"] / 1000
                remaining = duration - progress

                if track["id"] != current_id:
                    if current_id:
                        played = (played + [current_id])[-lyrics.NEIGHBOURS:]  # for guessing instrumental tracks
                    current_id = track["id"]
                    songs_since_news += 1
                    news_due = news_on and songs_since_news >= NEWS_EVERY and remaining >= NEWS_MIN_LEFT_S
                    plan_future = plan = switch_future = switch = None
                    prepared = prepared_extra = brief = None
                    match = match_song(ahead["track"], track) if ahead else None
                    if match and not news_due:
                        try:
                            brief = ahead["decide"].result()  # usually long done; else a few seconds
                            prepared = ahead["prep"]
                            prepared_extra = ahead.get("prep_extra")
                            log_brief(brief, "   director (decided during the last song): ")
                            if match == "version":
                                # Another copy of the song, other timings: keep the decision, plan its timing again
                                # (a drop-in, the extra drop-in, an outro entry). A plain talk break only depends on
                                # the next song, so it stays.
                                log(f"   ({track['name']} came on in place of {ahead['track']['name']}: same song, "
                                    "different length; timing it again)")
                                if brief["kind"] == "drop_in" or brief.get("entry") == "outro":
                                    if prepared:
                                        prepared.cancel()
                                        forget_prepared(prepared)
                                    prepared = None
                                if prepared_extra:
                                    prepared_extra.cancel()
                                    forget_prepared(prepared_extra)
                                    prepared_extra = None
                                if brief.get("entry") == "outro":
                                    lines_now, _ = lyrics.fetch(track["name"], track["artists"][0]["name"],
                                                                track["album"]["name"], duration, track["id"])
                                    tail = outro_tail(track, lines_now)
                                    brief = {**brief, "entry": "outro" if tail else "over_end", "outro_s": tail}
                        except Exception as e:
                            log(f"   ⚠ the decision made ahead failed ({type(e).__name__}); deciding now")
                        ahead = None
                    if brief is None:
                        if ahead:
                            log(f"   (dropped what was prepared for {ahead['track']['name']} [{ahead['track']['id']}]: "
                                f"{track['name']} [{track['id']}] came on)")
                            for f in (ahead["decide"], ahead["prep"], ahead.get("prep_extra")):
                                if f:
                                    f.cancel()
                                    forget_prepared(f)
                            if director:
                                director.forget_last()  # its decision for a song that didn't play
                        queue = [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"] if director else []
                        brief = fresh_brief(track, queue, progress)
                        log_brief(brief, "   director: ")
                    ahead, ahead_tried, ahead_checked = None, False, False
                    kind, length, angle = brief["kind"], brief["length"], brief["angle"]
                    entry, outro_s = brief["entry"] or "over_end", brief["outro_s"] or 0.0
                    if news_due:
                        kind, songs_since_news = "news", 0
                    extra = brief.get("extra") if kind in ("talk_break", "station_id") else None
                    extra_plan, extra_jumped, extra_done = None, False, extra is None
                    extra_future = None
                    if extra:
                        extra_future = prepared_extra or worker.submit(plan_drop_in, sp, writer, voice, track, progress,
                                                                       extra["length"], extra["angle"], None, True,
                                                                       list(played))
                    from_ahead = prepared is not None and kind == "talk_break"
                    if from_ahead:
                        switch_future = prepared
                    done = jumped = False
                    hold_until, hold_next = hold_next, 0.0
                    size = f" ({length.replace('_', '-')})" if length and kind != "news" else ""
                    if extra:
                        size += f" + a drop-in earlier ({extra['length'].replace('_', '-')})"
                    log(f"♪ {describe(track)}  ({lyrics.mmss(duration)[:-2]})  → ending: {KIND_LABELS[kind]}{size}"
                        + ("  [prepared ahead]" if prepared or prepared_extra else ""))
                    prefetch_next(sp)
                    if kind == "drop_in":
                        plan_future = prepared or worker.submit(plan_drop_in, sp, writer, voice, track, progress,
                                                                length, angle, played=list(played))
                    continue

                # ── One ahead: decide and prepare the next song's moment once this one's is ready ──
                own_ready = (done or kind in ("straight", "station_id")
                             or (kind == "drop_in" and plan is not None)
                             or (kind in ("talk_break", "news") and switch is not None))
                own_ready = own_ready and (extra_done or extra_plan is not None)
                if not ahead_tried and own_ready:
                    ahead_tried = True
                    queue = [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
                    upcoming = queue[0] if queue else None
                    if upcoming and not (news_on and songs_since_news + 1 >= NEWS_EVERY):  # news is prepared on its own
                        ahead = {"track": upcoming, "after": queue[1] if len(queue) > 1 else None, "prep": None,
                                 "after_ids": [t["id"] for t in queue[1:]], "played": [*played, track["id"]],
                                 # Its start is `remaining` away: a negative position, so timing and time checks fit.
                                 "decide": worker.submit(fresh_brief, upcoming, queue[1:], -remaining)}
                if ahead and not ahead.get("decided") and ahead["decide"].done():
                    try:
                        brief = ahead["decide"].result()
                    except Exception as e:
                        log(f"   ⚠ couldn't decide the next song ahead: {type(e).__name__}")
                        ahead = None
                    else:
                        up, after = ahead["track"], ahead["after"]
                        up_played, up_after = ahead["played"], ahead["after_ids"]
                        busy = brief["kind"] in ("drop_in", "talk_break") or bool(brief.get("extra"))
                        log(f"   next song ({up['name']}): {describe_brief(brief)}"
                            + (", preparing it now" if busy else " (nothing to prepare)"))
                        ahead["prep"] = None  # nothing to prepare ahead for a straight / station ID...
                        ahead["decided"] = True  # ...but don't look at it again
                        if brief["kind"] == "drop_in":
                            ahead["prep"] = worker.submit(plan_drop_in, sp, writer, voice, up, -remaining,
                                                          brief["length"], brief["angle"], after, False,
                                                          up_played, up_after)
                        elif brief["kind"] == "talk_break" and after:
                            up_end = time.monotonic() + remaining + up["duration_ms"] / 1000
                            ahead["prep"] = worker.submit(prepare_talk_break, sp, writer, voice, up, up_end,
                                                          brief["length"] or "standard", brief["angle"],
                                                          brief["entry"] or "over_end", after, up_played,
                                                          up_after[1:])
                        if brief.get("extra"):
                            ahead["prep_extra"] = worker.submit(plan_drop_in, sp, writer, voice, up, -remaining,
                                                                brief["extra"]["length"], brief["extra"]["angle"],
                                                                after, True, up_played, up_after)

                # ── Extra drop-in: a second moment in this song, before its talk break / station ID ──
                if not extra_done:
                    if extra_plan is None and extra_future is not None and extra_future.done():
                        try:
                            extra_plan = extra_future.result()
                        except Exception as e:
                            extra_plan = {"drop_in": False, "reason": f"planning failed ({type(e).__name__})"}
                        if extra_plan["drop_in"] and progress > extra_plan["start_seconds"] - 1:
                            extra_plan = {"drop_in": False, "reason": "that moment has already passed"}
                        if extra_plan["drop_in"]:
                            log(f"   extra drop-in: RJ in at {lyrics.mmss(extra_plan['start_seconds'])} for "
                                f"{extra_plan['speech']:.1f}s" + (" (no singing: light dip)" if extra_plan.get("instrumental") else "")
                                + f" · {extra_plan['moment']}")
                        else:
                            log(f"   no extra drop-in ({extra_plan['reason']})")
                            extra_done = True
                    elif extra_plan and extra_plan["drop_in"]:
                        target = extra_plan["start_seconds"] - JUMP_LEAD_S
                        if jump and not extra_jumped and progress >= hold_until and target > progress + 1:
                            extra_jumped = True
                            sp.seek_track(int(target * 1000))
                            log(f"   (jumped to {lyrics.mmss(target)})")
                            time.sleep(0.5)
                            continue
                        until = extra_plan["start_seconds"] - DIP_SECONDS - progress
                        if until <= 3:
                            time.sleep(max(until, 0))  # fine-grained wait for the exact moment
                            drop_in(sp, voice, extra_plan, playback)
                            extra_done = True
                            log("   extra drop-in done; on to this song's ending")
                            continue

                # ── Drop-in ──
                if kind == "drop_in" and not done:
                    if plan is None and plan_future is not None and plan_future.done():
                        try:
                            plan = plan_future.result()
                        except Exception as e:  # network hiccup etc.
                            plan = {"drop_in": False, "reason": f"planning failed ({type(e).__name__})"}
                        if plan["drop_in"] and progress > plan["start_seconds"] - 1:
                            plan = {"drop_in": False, "reason": "that moment has already passed"}
                        if plan["drop_in"]:
                            log(f"   plan: moment {lyrics.mmss(plan['moment_start_seconds'])}–{lyrics.mmss(plan['moment_end_seconds'])}"
                                + (" (no singing: light dip)" if plan.get("instrumental") else "") + ", "
                                f"RJ in at {lyrics.mmss(plan['start_seconds'])} for {plan['speech']:.1f}s "
                                f"(planned in {plan.get('plan_s', 0):.1f}s) · {plan['moment']}")
                            if plan.get("timing_note"):
                                log(f"   timing: Claude said {lyrics.mmss(plan['claude_start'])}, {plan['timing_note']}")
                        else:
                            log(f"   no drop-in ({plan['reason']}) → talk break instead")
                            kind, angle = "talk_break", None  # same length; the angle was for the hook
                            entry, outro_s = "over_end", 0.0
                    elif plan and plan["drop_in"] and jump and not jumped:
                        if progress >= hold_until:
                            jumped = True
                            target = max(plan["start_seconds"] - JUMP_LEAD_S, 0)
                            sp.seek_track(int(target * 1000))
                            log(f"   (jumped to {lyrics.mmss(target)})")
                            time.sleep(0.5)
                            continue
                    elif plan and plan["drop_in"]:
                        until = plan["start_seconds"] - DIP_SECONDS - progress
                        if until <= 3:
                            time.sleep(max(until, 0))  # fine-grained wait for the exact moment
                            drop_in(sp, voice, plan, playback)
                            done = True
                            log("   drop-in done; the song plays out, next song starts clean")
                            if jump:
                                time.sleep(JUMP_AFTER_S)
                                sp.next_track()
                                time.sleep(1)
                            continue

                # ── Straight ──
                if kind == "straight" and jump and not jumped and duration > JUMP_TO_END_S and progress >= hold_until:
                    jumped = True
                    sp.seek_track(int((duration - 12) * 1000))
                    log("   (jumped near the end to hear the straight segue)")
                    continue

                # ── Talk break / station ID ──
                if kind in ("talk_break", "station_id", "news") and not done:
                    # (a news bulletin needs its whole lead time to be prepared, or it misses its slot)
                    jump_to = NEWS_LEAD_S + 10 if kind == "news" else JUMP_TO_END_S + (outro_s if kind == "talk_break" else 0)
                    if jump and not jumped and extra_done and remaining > jump_to and progress >= hold_until:
                        jumped = True
                        sp.seek_track(int((duration - jump_to) * 1000))
                        log(f"   (jumped to {lyrics.mmss(duration - jump_to)})")
                        continue
                    lead = NEWS_LEAD_S if kind == "news" else phase3.LEAD_SECONDS + 10
                    if kind == "talk_break":
                        lead += outro_s  # an outro entry comes in that much earlier
                    if (from_ahead and not ahead_checked and kind == "talk_break" and switch and switch.get("line")
                            and remaining <= lead):
                        ahead_checked = True
                        nxt = next_in_queue(sp)
                        if nxt and nxt["id"] != switch["next_id"] and nxt["name"].lower() != switch["next_name"].lower():
                            log(f"   (the prepared talk break was for {switch['next_name']}, but {nxt['name']} is next: "
                                "writing a new one)")
                            switch_future = switch = None
                            done = False
                    if switch_future is None and remaining <= lead:
                        if kind == "news":
                            switch_future = worker.submit(prepare_news, sp, writer, voice, host, track,
                                                          bulletins % 2 == 0)  # weather on every other one
                            bulletins += 1
                        elif kind == "talk_break":
                            switch_future = worker.submit(prepare_talk_break, sp, writer, voice, track,
                                                          time.monotonic() + remaining, length or "standard", angle,
                                                          entry, played=list(played))
                        else:
                            switch_future = worker.submit(prepare_ident, sp, idents, jingles, idents_played)
                            idents_played += 1
                    if switch is None and switch_future is not None and switch_future.done():
                        try:
                            switch = switch_future.result() or {"line": None}
                        except Exception as e:
                            log(f"   ⚠ couldn't prepare the {KIND_LABELS[kind]}: {type(e).__name__}")
                            switch = {"line": None}
                        if switch.get("line") and kind == "news":
                            log(f"   news bulletin ready: {switch['seconds']:.0f}s, {len(switch['items'])} stories "
                                f"(prepared in {switch['prep_s']:.0f}s): {switch['line']}")
                        if switch.get("line") and kind == "talk_break":
                            post = talk_break_landing(switch)
                            if switch.get("b_instr") and switch.get("intro") == MAX_INTRO_S:
                                post += f" (next track {switch['b_instr']}: over the beat)"
                            if switch.get("duck"):
                                post += " (no singing under him: light dip)"
                            log(f"   talk break ready ({switch['length'].replace('_', '-')}): {switch['speech']:.1f}s, starts {switch['start_before_end']:.1f}s "
                                f"before the end · {post} (prepared in {switch['prep_s']:.1f}s"
                                + (", during the song before)" if from_ahead else ")"))
                        if not switch.get("line"):
                            done = True
                    if switch and switch.get("line") and remaining <= switch["start_before_end"]:
                        # Same transition engine for both: music dips under the voice, the song hands
                        # over, music comes back up when he stops.
                        phase3.on_air(sp, voice, switch, playback, overlap=switch["overlap"],
                                      pause_song_a=switch["pause_song_a"], duck=switch.get("duck"))
                        done = True
                        # --jump: let the next song's vocals come in before skipping ahead in it.
                        hold_next = (switch.get("intro") or 3) + 5
                        continue

                near = (kind == "drop_in" and plan and plan.get("drop_in") and not done
                        and plan["start_seconds"] - progress < 6) or remaining < 30 or (
                    not extra_done and extra_plan and extra_plan.get("drop_in")
                    and extra_plan["start_seconds"] - progress < 6)
                time.sleep(0.25 if near else 1.0)
            except SpotifyLoginExpired:
                raise
            except (requests.RequestException, spotipy.SpotifyException) as e:
                # A network blip or Spotify hiccup must never freeze or end the show.
                log(f"   ⚠ Spotify unreachable ({type(e).__name__}); retrying in 3s")
                time.sleep(3)
    except KeyboardInterrupt:
        print("\nOff air. 👋")
    except SpotifyLoginExpired as e:
        print(f"\n⚠ {e}")
    finally:
        worker.shutdown(wait=False, cancel_futures=True)
        _prefetcher.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
