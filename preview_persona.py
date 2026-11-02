"""Hear a host's personality quickly: write a few between-song links for made-up song pairs,
voice them, and save them. No Spotify needed.

Usage:
    python preview_persona.py --host pop            # Roxy -> samples/persona/pop_*.wav
    python preview_persona.py --host rock           # RJ Mike (Michael's voice)
    python preview_persona.py --host hiphop         # Big Smoke on Lowrider 104.7
    python preview_persona.py --host pop --no-voice # text only (faster)
"""

import os
import sys
import time

import soundfile as sf

from rj import hosts
from rj.writer import RJWriter


def track(name: str, artist: str, album: str, year: str) -> dict:
    return {"name": name, "artists": [{"name": artist}], "album": {"name": album, "release_date": year}}


SONG_RUNS = {
    "hiphop": [
        track("It Was a Good Day", "Ice Cube", "The Predator", "1992"),
        track("Nuthin' But A \"G\" Thang", "Dr. Dre", "The Chronic", "1992"),
        track("Gin and Juice", "Snoop Dogg", "Doggystyle", "1993"),
        track("Regulate", "Warren G", "Regulate... G Funk Era", "1994"),
        track("California Love", "2Pac", "All Eyez on Me", "1996"),
        track("Hate It or Love It", "The Game", "The Documentary", "2005"),
        track("Alright", "Kendrick Lamar", "To Pimp a Butterfly", "2015"),
    ],
    "pop": [
        track("Toxic", "Britney Spears", "In the Zone", "2003"),
        track("Umbrella", "Rihanna", "Good Girl Gone Bad", "2007"),
        track("Party Rock Anthem", "LMFAO", "Sorry for Party Rocking", "2011"),
        track("Shut Up and Dance", "Walk the Moon", "Talking Is Hard", "2014"),
        track("Blinding Lights", "The Weeknd", "After Hours", "2019"),
        track("Levitating", "Dua Lipa", "Future Nostalgia", "2020"),
        track("Espresso", "Sabrina Carpenter", "Short n' Sweet", "2024"),
    ],
    "rock": [
        track("Rebel Yell", "Billy Idol", "Rebel Yell", "1983"),
        track("The Look", "Roxette", "Look Sharp!", "1988"),
        track("Livin' On A Prayer", "Bon Jovi", "Slippery When Wet", "1986"),
        track("Should I Stay or Should I Go", "The Clash", "Combat Rock", "1982"),
        track("I Love Rock 'N Roll", "Joan Jett & the Blackhearts", "I Love Rock 'N Roll", "1981"),
        track("Highway to Hell", "AC/DC", "Highway to Hell", "1979"),
        track("Basket Case", "Green Day", "Dookie", "1994"),
    ],
}


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    with_voice = "--no-voice" not in sys.argv
    writer = RJWriter(host)
    voice = None
    if with_voice:
        from rj.voice import RJVoice
        voice = RJVoice(host.voice, host.voice_speed, host.voice_pitch)
        os.makedirs("samples/persona", exist_ok=True)

    print(f"{host.rj_name} on {host.station.name} {host.station.frequency} ({writer.model})\n")
    songs = SONG_RUNS[host.key]
    for i, (ended, upcoming) in enumerate(zip(songs, songs[1:]), 1):
        t0 = time.monotonic()
        line = writer.write_link(ended, upcoming)
        took = time.monotonic() - t0
        print(f"{i}. {ended['name']} -> {upcoming['name']}  ({took:.1f}s)")
        print(f"   {line}")
        if voice:
            audio, sr = voice.synth(line)
            path = f"samples/persona/{host.key}_{i:02d}.wav"
            sf.write(path, audio, sr)
            print(f"   voiced: {len(audio) / sr:.1f}s -> {path}")
        print()


if __name__ == "__main__":
    main()
