"""Render the same RJ line in several candidate voices so you can pick one.

Usage:
    python voice_audition.py          # writes samples/*.wav
    python voice_audition.py --play   # also plays each one
"""

import os
import sys
import time

import soundfile as sf

from rj.voice import RJVoice

LINE = (
    "Hey there, Los Santos, you're locked in to the late shift. "
    "That was the Eagles, smooth as a Sunday cruise down the coast highway. "
    "Now let's turn it up a notch, because here's Glenn Frey, and The Heat Is On."
)

# name: (voice blend, speed, pitch)
CANDIDATES = {
    "1_onyx": ("am_onyx", 0.95, 1.0),
    "2_michael": ("am_michael", 0.95, 1.0),
    "3_fenrir": ("am_fenrir", 0.95, 1.0),
    "4_george_british": ("bm_george", 0.95, 1.0),
    "5_onyx_deep": ("am_onyx", 0.95, 0.92),
    "6_onyx_michael_deep": ("am_onyx:70,am_michael:30", 0.95, 0.92),
    "7_michael_fenrir_deep": ("am_michael:50,am_fenrir:50", 0.92, 0.90),
    "8_onyx_george_extra_deep": ("am_onyx:60,bm_george:40", 0.92, 0.86),
}


def main() -> None:
    os.makedirs("samples", exist_ok=True)
    play = "--play" in sys.argv
    for name, (blend, speed, pitch) in CANDIDATES.items():
        voice = RJVoice(blend, speed, pitch)
        started = time.monotonic()
        audio, sr = voice.synth(LINE)
        took = time.monotonic() - started
        path = f"samples/{name}.wav"
        sf.write(path, audio, sr)
        print(f"{path:40s} {len(audio) / sr:5.1f}s of audio, generated in {took:.1f}s", flush=True)
        if play:
            RJVoice.play(audio, sr)


if __name__ == "__main__":
    main()
