"""Expected values from the PC (Python) code for the phone's parity tests (ShowLogicTest).

Usage: python make_parity.py . parity.json, then run the phone tests with PARITY_JSON=parity.json and
LYRICS_DIR=cache/lyrics (cd android; gradlew testDebugUnitTest). The phone's logic must match these answers."""
import glob
import json
import os
import sys

sys.path.insert(0, sys.argv[1])
from rj import lyrics  # noqa: E402
from rj.writer import _clean, drop_in_window, fit_drop_in, outro_plan, post_total  # noqa: E402

out = {"lyrics": {}, "fit": [], "timing": {"post": [], "outro": [], "window": []}, "clean": []}
for path in sorted(glob.glob(os.path.join(sys.argv[1], "cache", "lyrics", "*.json")))[:40]:
    lines = [tuple(x) for x in json.load(open(path, encoding="utf-8"))]
    if not lines:
        continue
    duration = round(lines[-1][0] + 20.0, 2)
    out["lyrics"][os.path.basename(path)] = {
        "duration": duration,
        "excerpt": lyrics.ending_excerpt(lines, duration),
        "first_vocal": lyrics.first_vocal(lines),
        "excerpt_from_60": lyrics.excerpt_from(lines, duration, 60.0),
        "shape": lyrics.shape(lines, duration),
        "vocals_end": lyrics.vocals_end(lines),
        "singing": [[a, b, lyrics.singing_between(lines, a, b)]
                    for a, b in ((0, 8), (30, 40), (61, 66), (duration - 15, duration))],
    }
for m_start, m_end, start, speech in [(100, 120, 101, 5), (100, 120, 110, 15), (50, 60, 58, 12), (30, 45, 35, 4)]:
    s, note = fit_drop_in({"moment_start_seconds": m_start, "moment_end_seconds": m_end, "start_seconds": start}, speech)
    out["fit"].append({"in": [m_start, m_end, start, speech], "start": s, "note": note})
for length in ("one_liner", "short", "standard", "long"):
    for intro in (2.0, 6.0, 12.0, 19.5, 22.0, 25.0):
        out["timing"]["post"].append({"length": length, "intro": intro, "total": post_total(length, intro)})
    for tail in (6.0, 10.0, 20.0, 29.0):
        for intro in (None, 5.0, 25.0):
            l2, total = outro_plan(length, tail, intro)
            out["timing"]["outro"].append({"length": length, "tail": tail, "intro": intro, "out_length": l2, "total": total})
for duration, progress, prep, before in [(240, 0, 45, False), (240, -100, 45, True), (180, 60, 45, False), (300, 10, 25, True)]:
    e, latest = drop_in_window(duration, progress, prep, before)
    out["timing"]["window"].append({"in": [duration, progress, prep, before], "earliest": e, "latest": latest})
for raw in ['"Up next, Roxette."', "Stay right there.​", "Take me to the beach, honestly.\x00",
            "who never asked anyone's permission to stay or go.”,", "Hall &amp; Oates, baby.",
            "moment_start_seconds_placeholder Hello there.</br>", "Wait, what?"]:
    out["clean"].append({"in": raw, "out": _clean(raw)})
from rj.writer import quotes_lyrics  # noqa: E402
excerpt = "[2:31.5] So scandalous, baby\n[2:35.0] Take me for a ride, ride\n   (9s with no vocals)\n[3:58.0] (song ends)"
out["quotes"] = [{"line": line, "excerpt": excerpt, "quotes": quotes_lyrics(line, excerpt)}
                 for line in ("Fine, take me for a ride then, honestly.", "Four scandalous in a row, nobody blinks.",
                              "Hands in your lap, please.", "So scandalous baby, says Mis-Teeq.")]
from rj.writer import repeated_phrases  # noqa: E402
tics = ["Jane Child, big hair. Fair warning: the synths take their sweet time getting going.",
        "NJOI with Anthem. Fair warning, it takes its sweet time getting going.",
        "On Neon one-oh-one point five. The night's still young.",
        "Tell It to My Heart, on Neon one-oh-one point five. The night's still young."]
skip = "Neon one-oh-one point five The night's still young Roxy"
out["phrases"] = {"lines": tics, "skip": skip, "found": repeated_phrases(tics, skip=skip)}
json.dump(out, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"{len(out['lyrics'])} songs, {len(out['timing']['post'])} post, {len(out['timing']['outro'])} outro cases")
