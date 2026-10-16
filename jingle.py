"""Station jingles: a short rock sting with the station name, built from scratch (no samples, no
music model). Everything is synthesized with numpy:

- Guitars: Karplus-Strong plucked strings (a burst of noise circulating in a delay line one
  period long, softened a little on every pass: it rings like a string), stacked into power
  chords, then distorted (tanh) and rounded off like a guitar cabinet. Two takes, panned left
  and right ("double-tracking"), make it wide.
- Drums: a kick (a sine sweeping down in pitch), a snare (filtered noise plus a tone), a crash
  (bright noise with a long decay).
- Voice: the host's Kokoro voice, deeper, slower and bass-boosted like an imaging announcer,
  with a delay ("eight... eight...") on the last line. The band dips under the voice (sidechain).
- Reverb: convolution with a burst of decaying noise.

Usage:
    python jingle.py                # Midnight Amp jingles -> samples/jingles/ (to listen to)
    python jingle.py --host pop     # (same rock band, Roxy's station and voice)
    python jingle.py --use          # ...and put them on air: audio/jingles/ (the PC show and the phone app)
"""

import os
import sys

import numpy as np
import soundfile as sf

from rj import hosts
from rj.voice import RJVoice

SR = 44100
BPM = 138
BEAT = 60 / BPM
rng = np.random.default_rng(7)

# Power chords: root, fifth, octave (Hz).
CHORDS = {
    "E5": (82.41, 123.47, 164.81),
    "G5": (98.00, 146.83, 196.00),
    "A5": (110.00, 164.81, 220.00),
    "B5": (123.47, 185.00, 246.94),
    "D5": (146.83, 220.00, 293.66),
}


# ── Filters (FFT-based: the whole clip at once) ─────────────────────────────

def band(x: np.ndarray, low: float = 0, high: float = SR / 2) -> np.ndarray:
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    gain = np.ones_like(f)
    if low:
        gain *= 1 / np.sqrt(1 + (low / np.maximum(f, 1e-3)) ** 4)  # 2nd-order-ish high-pass
    if high < SR / 2:
        gain *= 1 / np.sqrt(1 + (f / high) ** 4)  # 2nd-order-ish low-pass
    return np.fft.irfft(spec * gain, len(x))


def convolve(x: np.ndarray, ir: np.ndarray) -> np.ndarray:
    n = len(x) + len(ir) - 1
    size = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:n]


def reverb_ir(seconds: float = 1.6, decay: float = 3.2) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    ir = rng.standard_normal(len(t)) * np.exp(-t * decay)
    return band(ir, 200, 6000) * 0.02


# ── Instruments ─────────────────────────────────────────────────────────────

def string(freq: float, seconds: float, ring: float) -> np.ndarray:
    """Karplus-Strong: [ring] is how long the note takes to die away (seconds to -60 dB)."""
    period = int(round(SR / freq))
    n = int(seconds * SR)
    damp = 10 ** (-3 / (ring * freq))  # per pass round the loop
    y = np.zeros(n + period + 1)
    pick = band(rng.uniform(-1, 1, period), 0, 2200)  # a softer pick: more body, less fizz
    y[1:period + 1] = pick - pick.mean()  # no DC offset (it would never die away)
    for s in range(period + 1, n + period + 1, period):  # one period at a time (vectorized)
        e = min(s + period, len(y))
        y[s:e] = damp * 0.5 * (y[s - period:e - period] + y[s - period - 1:e - period - 1])
    return y[period + 1:period + 1 + n]


def power_chord(name: str, seconds: float, muted: bool = False) -> np.ndarray:
    """A strummed power chord through a distortion pedal and a cabinet."""
    ring = 0.25 if muted else 3.0
    out = np.zeros(int(seconds * SR))
    for i, f in enumerate(CHORDS[name]):
        offset = int(i * 0.006 * SR)  # down-strum: strings a few ms apart
        note = string(f, seconds, ring)
        out[offset:] += note[:len(out) - offset]
    drive = 6 if muted else 10
    out = np.tanh(drive * out / (np.abs(out).max() + 1e-9))  # distortion
    out = band(out, 90, 3800)  # cabinet: no fizz, no mud
    fade = np.ones_like(out)
    fade[-int(0.02 * SR):] = np.linspace(1, 0, int(0.02 * SR))  # no click when a note is cut
    return out * fade * (0.6 if muted else 1.0)


def kick() -> np.ndarray:
    t = np.arange(int(0.4 * SR)) / SR
    f = 45 + 90 * np.exp(-t * 35)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 7)
    click = rng.standard_normal(len(t)) * np.exp(-t * 400) * 0.3
    return body + click


def snare() -> np.ndarray:
    t = np.arange(int(0.3 * SR)) / SR
    noise = band(rng.standard_normal(len(t)), 300, 9000) * np.exp(-t * 16)
    tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30) * 0.6
    return (noise * 0.8 + tone)


def crash() -> np.ndarray:
    t = np.arange(int(2.8 * SR)) / SR
    return band(rng.standard_normal(len(t)), 4500) * np.exp(-t * 1.6) * 0.5


# ── Voice ───────────────────────────────────────────────────────────────────

def to_sr(audio: np.ndarray, sr: int) -> np.ndarray:
    n = int(len(audio) * SR / sr)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)


def imaging_voice(voice: RJVoice, text: str) -> np.ndarray:
    audio, sr = voice.synth(text)
    v = to_sr(audio, sr)
    v = v + band(v, 0, 220) * 1.0  # low-end boost (about +6 dB of chest below ~200 Hz)
    v = v / (np.abs(v).max() + 1e-9)
    v = np.tanh(2.5 * v) / np.tanh(2.5)  # compressed, up-front
    double = np.concatenate([np.zeros(int(0.012 * SR)), v])[:len(v)]
    return v * 0.9 + band(double, 150, 5000) * 0.12  # just a hint of doubling (more sounds echoey)


def delay(x: np.ndarray, seconds: float = 0.32, feedback: float = 0.25, repeats: int = 2) -> np.ndarray:
    d = int(seconds * SR)
    out = np.concatenate([x, np.zeros(d * repeats)])
    echo = x.copy()
    for k in range(1, repeats + 1):
        echo = band(echo, 300, 3500) * feedback  # each repeat darker and quieter
        out[k * d:k * d + len(echo)] += echo
    return out


# ── Arrangement ─────────────────────────────────────────────────────────────

class Mix:
    def __init__(self, seconds: float):
        n = int(seconds * SR)
        self.guitar = np.zeros((n, 2))
        self.drums = np.zeros(n)
        self.voice = np.zeros(n)

    def _add(self, bus: np.ndarray, t: float, x: np.ndarray, gain: float = 1.0):
        i = int(t * SR)
        x = x[:max(0, len(bus) - i)]
        bus[i:i + len(x)] += x * gain

    def chord(self, t: float, name: str, beats: float, muted: bool = False):
        seconds = beats * BEAT
        for ch, delay_s in ((0, 0.0), (1, 0.011)):  # two takes, panned
            self._add(self.guitar[:, ch], t + delay_s, power_chord(name, seconds, muted))

    def hit(self, t: float, *drums: str):
        for d in drums:
            self._add(self.drums, t, {"kick": kick, "snare": snare, "crash": crash}[d](),
                      {"kick": 1.0, "snare": 0.7, "crash": 0.45}[d])

    def say(self, t: float, audio: np.ndarray):
        self._add(self.voice, t, audio)

    def render(self) -> np.ndarray:
        # Sidechain: the band dips while the voice talks (smoothed envelope).
        env = np.abs(self.voice)
        win = int(0.08 * SR)
        env = np.convolve(env, np.ones(win) / win, mode="same")
        duck = 1 - 0.65 * np.clip(env / (env.max() + 1e-9) * 3, 0, 1)
        guitar = self.guitar * duck[:, None] * 0.32
        drums = self.drums * (0.6 + 0.4 * duck) * 0.55
        music = guitar + drums[:, None]
        wet = np.stack([convolve(music[:, c], reverb_ir()) [:len(music)] for c in (0, 1)], axis=1)
        vwet = convolve(self.voice, reverb_ir(1.2, 4.0))[:len(self.voice)]
        mix = music + wet * 0.6 + (self.voice + vwet * 0.12)[:, None] * 1.35  # voice up front, nearly dry
        mix = np.tanh(1.3 * mix / (np.abs(mix).max() + 1e-9))  # glue + limiter
        return (mix / np.abs(mix).max() * 0.89).astype(np.float32)  # peak about -1 dB


def trim_tail(x: np.ndarray, fade: float = 0.25) -> np.ndarray:
    """Cut the silence at the end and fade out the last moment."""
    loud = np.nonzero(np.abs(x).max(axis=1) > 0.003)[0]
    end = min(len(x), (loud[-1] if len(loud) else len(x)) + int(0.05 * SR))
    x = x[:end].copy()
    n = int(fade * SR)
    x[-n:] *= np.linspace(1, 0, n)[:, None]
    return x


def riff(m: "Mix", t: float, last: str = "A5", hold: float = 0.5, crash: bool = False) -> float:
    """The house riff, E E . G <last>, starting at beat [t]; [last] rings for [hold] beats. Returns the
    beat it ends on."""
    b = BEAT
    m.hit(t * b, "kick", *(["crash"] if crash else [])); m.chord(t * b, "E5", 0.5)
    m.hit((t + 0.5) * b, "kick"); m.chord((t + 0.5) * b, "E5", 0.5)
    m.hit((t + 1) * b, "snare")
    m.hit((t + 1.5) * b, "kick"); m.chord((t + 1.5) * b, "G5", 0.5)
    m.hit((t + 2) * b, "kick"); m.chord((t + 2) * b, last, hold)
    return t + 2 + hold


def ending(m: "Mix", t: float) -> None:
    """Close: G A (eighths), snare, then a big E with the crash, left to ring out."""
    b = BEAT
    m.hit(t * b, "kick"); m.chord(t * b, "G5", 0.5)
    m.hit((t + 0.5) * b, "kick"); m.chord((t + 0.5) * b, "A5", 0.5)
    m.hit((t + 1) * b, "snare")
    m.hit((t + 1.5) * b, "kick", "crash"); m.chord((t + 1.5) * b, "E5", 7)


def next_half_beat(seconds: float) -> float:
    return float(np.ceil(seconds / BEAT * 2) / 2)


def jingle_slam(voice: RJVoice, name: str, freq: str) -> np.ndarray:
    """Riff twice -> name over the held chord -> snare fill -> big hit -> frequency (echo) ->
    ending riff and a ring-out. About 10 s."""
    v_name = imaging_voice(voice, f"This is {name}.")
    v_freq = delay(imaging_voice(voice, f"{freq} FM."))
    m = Mix(20)
    b = BEAT
    t = riff(m, 0, "A5", 0.5, crash=True)  # bar 1
    t = riff(m, t + 0.5, "B5", 0.5)  # bar 2, answers with B
    m.hit((t + 0.5) * b, "kick", "crash"); m.chord((t + 0.5) * b, "A5", 4)  # hold under the name
    say_at = (t + 0.75) * b
    m.say(say_at, v_name)
    fill = next_half_beat(say_at + len(v_name) / SR)
    for k in range(4):
        m.hit((fill + k * 0.25) * b, "snare")
    big = fill + 1
    m.hit(big * b, "kick", "crash"); m.chord(big * b, "E5", 4)
    m.say(big * b + 0.08, v_freq)
    ending(m, next_half_beat(big * b + 0.08 + len(v_freq) / SR - 0.4))
    return trim_tail(m.render(), 0.8)


def jingle_chug(voice: RJVoice, name: str, freq: str, tagline: str) -> np.ndarray:
    """A bar of chugs building up, chugs under the name, a lift into the frequency, the tagline over
    the ring-out, then the ending riff. About 10 s."""
    v_name = imaging_voice(voice, f"You're on {name}.")
    v_freq = imaging_voice(voice, f"{freq} FM.")
    v_tag = delay(imaging_voice(voice, tagline), 0.28, 0.2, 2)
    m = Mix(20)
    b = BEAT

    def chugs(start: float, until: float):
        t = start
        while t < until:
            m.chord(t * b, "E5", 0.5, muted=True)
            if t % 1 == 0:
                m.hit(t * b, "snare" if t % 2 else "kick")
            t += 0.5

    m.hit(0, "kick", "crash"); m.chord(0, "E5", 1)
    chugs(1, 4)  # build-up bar before he talks
    m.hit(4 * b, "kick", "crash"); m.chord(4 * b, "E5", 0.5)
    m.say(4 * b, v_name)
    lift = 4.5 + next_half_beat(len(v_name) / SR + 0.1)
    chugs(4.5, lift)
    m.hit(lift * b, "kick"); m.chord(lift * b, "D5", 0.5)
    m.hit((lift + 0.5) * b, "kick"); m.chord((lift + 0.5) * b, "E5", 0.5)
    m.hit((lift + 1) * b, "snare"); m.chord((lift + 1) * b, "G5", 0.5)
    m.hit((lift + 1.5) * b, "kick", "crash"); m.chord((lift + 1.5) * b, "A5", 6)
    t_freq = (lift + 1.5) * b + 0.08
    m.say(t_freq, v_freq)
    t_tag = t_freq + len(v_freq) / SR + 0.15
    m.say(t_tag, v_tag)
    ending(m, next_half_beat(t_tag + len(v_tag) / SR - 0.5))
    return trim_tail(m.render(), 0.8)


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    s = host.station
    # Imaging voice: the host's voice, deeper and slower than on air.
    voice = RJVoice(host.voice, host.voice_speed * 0.92, host.voice_pitch * 0.92)
    out = "audio/jingles" if "--use" in sys.argv else "samples/jingles"
    os.makedirs(out, exist_ok=True)
    slug = s.name.lower().replace(" ", "_")
    for label, audio in [
        ("slam", jingle_slam(voice, s.name, s.frequency_spoken)),
        ("chug", jingle_chug(voice, s.name, s.frequency_spoken, s.taglines[0])),
    ]:
        path = f"{out}/{slug}_{label}.wav"
        sf.write(path, audio, SR)
        print(f"{path}  ({len(audio) / SR:.1f}s)")


if __name__ == "__main__":
    main()
