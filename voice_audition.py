"""Render the same RJ line in several candidate voices so you can pick one.

Usage:
    python voice_audition.py                  # Michael's candidates (rock host) -> samples/*.wav
    python voice_audition.py --set pop        # the pop host's candidates -> samples/pop/*.wav
    python voice_audition.py --set pop --play # also plays each one
    python voice_audition.py --set pop_high   # brighter, higher-pitched pop takes -> samples/pop_high/*.wav
    python voice_audition.py --set westcoast  # the West Coast hip hop host's candidates -> samples/westcoast/*.wav
"""

import os
import sys
import time

import soundfile as sf

from rj.voice import RJVoice

# Each set: the sample line, then name: (voice blend, speed, pitch).
SETS = {
    "rock": (
        "Hey there, Los Santos, you're locked in to the late shift. "
        "That was the Eagles, smooth as a Sunday cruise down the coast highway. "
        "Now let's turn it up a notch, because here's Glenn Frey, and The Heat Is On.",
        {
            "1_onyx": ("am_onyx", 0.95, 1.0),
            "2_michael": ("am_michael", 0.95, 1.0),
            "3_fenrir": ("am_fenrir", 0.95, 1.0),
            "4_george_british": ("bm_george", 0.95, 1.0),
            "5_onyx_deep": ("am_onyx", 0.95, 0.92),
            "6_onyx_michael_deep": ("am_onyx:70,am_michael:30", 0.95, 0.92),
            "7_michael_fenrir_deep": ("am_michael:50,am_fenrir:50", 0.92, 0.90),
            "8_onyx_george_extra_deep": ("am_onyx:60,bm_george:40", 0.92, 0.86),
        },
    ),
    # The late-night pop host: bubbly, flirty, funny. British voices first (the party-girl vibe),
    # then the brightest American ones, and two blends.
    "pop": (
        "Hiya, gorgeous, it's way past your bedtime and I am not one bit sorry about it. "
        "This next one goes out to everyone texting their ex right now. "
        "Put the phone down, babe, and dance with me instead.",
        {
            "01_bf_emma": ("bf_emma", 1.1, 1.0),
            "02_bf_isabella": ("bf_isabella", 1.1, 1.0),
            "03_bf_alice": ("bf_alice", 1.1, 1.0),
            "04_bf_lily": ("bf_lily", 1.1, 1.0),
            "05_af_heart": ("af_heart", 1.1, 1.0),
            "06_af_bella": ("af_bella", 1.1, 1.0),
            "07_af_nicole": ("af_nicole", 1.1, 1.0),
            "08_af_sky": ("af_sky", 1.1, 1.0),
            "09_af_sarah": ("af_sarah", 1.1, 1.0),
            "10_af_nova": ("af_nova", 1.1, 1.0),
            "11_emma_bella": ("bf_emma:60,af_bella:40", 1.1, 1.0),
            "12_isabella_heart": ("bf_isabella:50,af_heart:50", 1.1, 1.0),
        },
    ),
}

# The old-school West Coast hip hop host: deep, smooth, laid-back. Kokoro has no ethnicity or accent
# setting, so these are its American male voices (minus Michael, who is RJ Mike), deeper takes and blends;
# the persona itself comes from the writing.
SETS["westcoast"] = (
    "What's good, night owls, you're locked in with your boy on the late shift, keeping it West Coast all night long. "
    "That right there was some real G-funk, the kind you play with the windows down and the bass all the way up. "
    "Now we're sliding back to ninety-two for a straight-up classic, so lean back and stay smooth.",
    {
        "01_onyx": ("am_onyx", 1.0, 1.0),
        "02_fenrir": ("am_fenrir", 1.0, 1.0),
        "03_echo": ("am_echo", 1.0, 1.0),
        "04_eric": ("am_eric", 1.0, 1.0),
        "05_puck": ("am_puck", 1.0, 1.0),
        "06_adam": ("am_adam", 1.0, 1.0),
        "07_liam": ("am_liam", 1.0, 1.0),
        "08_santa": ("am_santa", 1.0, 1.0),
        "09_onyx_deep": ("am_onyx", 0.98, 0.94),
        "10_fenrir_deep": ("am_fenrir", 0.98, 0.94),
        "11_onyx_fenrir": ("am_onyx:60,am_fenrir:40", 1.0, 0.96),
        "12_onyx_echo": ("am_onyx:50,am_echo:50", 1.0, 0.95),
        "13_fenrir_puck": ("am_fenrir:60,am_puck:40", 1.02, 0.97),
        "14_onyx_santa": ("am_onyx:70,am_santa:30", 0.98, 0.95),
        "15_adam_deep": ("am_adam", 0.98, 0.94),
        "16_adam_deeper": ("am_adam", 0.97, 0.90),
        "17_adam_deeper_faster": ("am_adam", 1.12, 0.90),  # 16, 15% faster (user)
    },
)

# Brighter, higher-pitched takes on the pop candidates (pitch > 1 raises it): +8% and +14%.
_POP_LINE, _ = SETS["pop"]
SETS["pop_high"] = (_POP_LINE, {
    f"{name}_p{round((pitch - 1) * 100):02d}": (blend, 1.12, pitch)
    for name, blend in [
        ("01_bf_emma", "bf_emma"), ("02_bf_isabella", "bf_isabella"), ("03_bf_alice", "bf_alice"),
        ("04_bf_lily", "bf_lily"), ("05_af_heart", "af_heart"), ("06_af_bella", "af_bella"),
        ("08_af_sky", "af_sky"), ("10_af_nova", "af_nova"),
        ("11_emma_bella", "bf_emma:60,af_bella:40"), ("12_isabella_heart", "bf_isabella:50,af_heart:50"),
    ]
    for pitch in (1.08, 1.14)
})


def main() -> None:
    name = sys.argv[sys.argv.index("--set") + 1] if "--set" in sys.argv else "rock"
    line, candidates = SETS[name]
    out_dir = "samples" if name == "rock" else f"samples/{name}"
    os.makedirs(out_dir, exist_ok=True)
    play = "--play" in sys.argv
    for sample, (blend, speed, pitch) in candidates.items():
        voice = RJVoice(blend, speed, pitch)
        started = time.monotonic()
        audio, sr = voice.synth(line)
        took = time.monotonic() - started
        path = f"{out_dir}/{sample}.wav"
        sf.write(path, audio, sr)
        print(f"{path:40s} {len(audio) / sr:5.1f}s of audio, generated in {took:.1f}s", flush=True)
        if play:
            RJVoice.play(audio, sr)


if __name__ == "__main__":
    main()
