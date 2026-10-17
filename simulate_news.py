"""Dry run of the news & updates segment: fetch real news (RSS feeds + web search about the artists in
Spotify's queue) and the weather, then have the RJ write segments. Prints each script with the items and
sources it used, so accuracy and tone can be checked. Nothing plays.

Usage:
    python simulate_news.py                  # RJ Mike (rock feeds)
    python simulate_news.py --host pop       # Roxy (pop and celebrity feeds)
    python simulate_news.py --no-search      # skip the web search about queue artists
    python simulate_news.py --voice          # also voice the segments (samples/news/)
"""

import os
import sys
import time

from dotenv import load_dotenv

from rj import hosts, news
from rj.spotify_client import get_spotify
from rj.writer import RJWriter


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True, encoding="utf-8")
    load_dotenv()
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    writer = RJWriter(host)
    print(f"{host.rj_name} on {host.station.name} ({writer.model})\n")

    t0 = time.monotonic()
    w = news.weather()
    print(f"Weather ({time.monotonic() - t0:.1f}s): {w}\n")

    t0 = time.monotonic()
    items = news.feed_items(host.key)
    print(f"Feeds: {len(items)} items from the last {news.FEED_MAX_AGE.days} days ({time.monotonic() - t0:.1f}s)")
    for i in items[:6]:
        print(f"   {i.for_prompt()[:150]}")
    print("   ...\n")

    queue_artists, upcoming = [], None
    try:
        sp = get_spotify()
        pb = sp.current_playback()
        tracks = ([pb["item"]] if pb and pb.get("item") else []) + [
            t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
        queue_artists = list(dict.fromkeys(t["artists"][0]["name"] for t in tracks[:6]))
        if len(tracks) > 1:
            upcoming = f'"{tracks[1]["name"]}" by {tracks[1]["artists"][0]["name"]}'
    except Exception as e:
        print(f"(no Spotify queue: {e})")
    print(f"Queue artists: {', '.join(queue_artists) or '(none)'}\n")

    found = []
    if "--no-search" not in sys.argv and len(queue_artists) > 1:
        t0 = time.monotonic()
        found = news.artist_items(writer, queue_artists[1:2])
        print(f"Web search about the next song's artist ({', '.join(queue_artists[1:2])}) ({time.monotonic() - t0:.1f}s): {len(found)} recent stories")
        for i in found:
            print(f"   {i.for_prompt()[:200]}")
            print(f"      {i.url}")
        print()

    voice = None
    if "--voice" in sys.argv:
        from rj.voice import RJVoice
        import soundfile as sf
        voice = RJVoice(host.voice, host.voice_speed, host.voice_pitch)
        os.makedirs("samples/news", exist_ok=True)

    runs = [("general news + weather", items, w), ("next artist + feeds, no weather", found + items, None)]
    for n, (label, pool, weather_line) in enumerate(runs, 1):
        t0 = time.monotonic()
        seg = news.write_segment(writer, pool, weather_line, queue_artists[1:2], upcoming)
        took = time.monotonic() - t0
        words = len(seg["script"].split())
        print(f"── Segment {n}: {label}  ({took:.1f}s, {words} words, ~{seg['seconds_estimate']:.0f}s est.)")
        print(seg["script"])
        by_id = {i.id: i for i in pool}
        for iid in seg["items"]:
            i = by_id.get(iid)
            print(f"   used [{iid}] " + (f"{i.source}: {i.headline} ({i.url})" if i else "?? unknown id"))
        if voice:
            jingles = news.pieces(host)
            parts = [seg["opening"], *seg["stories"], seg["closing"]]
            voiced = [voice.synth(t) for t in parts]
            if jingles:
                audio, sr = news.assemble(voiced, jingles)
                path = f"samples/news/{host.key}_bulletin_{n}.wav"
            else:
                import numpy as np
                audio, sr = np.concatenate([a for a, _ in voiced]), voiced[0][1]
                path = f"samples/news/{host.key}_{n}.wav"
            sf.write(path, audio, sr)
            print(f"   voiced: {len(audio) / sr:.1f}s -> {path}")
        print()


if __name__ == "__main__":
    main()
