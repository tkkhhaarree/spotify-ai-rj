"""Station jingles: a short sting with the station name, built from scratch (no samples, no music
model). Midnight Amp gets rock (guitars), Neon gets pop (synths). Everything is synthesized with numpy:

- Guitars: Karplus-Strong plucked strings (a burst of noise circulating in a delay line one
  period long, softened a little on every pass: it rings like a string), stacked into power
  chords, then distorted (tanh) and rounded off like a guitar cabinet. Two takes, panned left
  and right ("double-tracking"), make it wide.
- Drums: a kick (a sine sweeping down in pitch), a snare (filtered noise plus a tone), a crash
  (bright noise with a long decay).
- Voice: the host's Kokoro voice, deeper, slower and bass-boosted like an imaging announcer,
  with a delay ("eight... eight...") on the last line. The band dips under the voice (sidechain).
- Pop (Neon): "supersaw" chords (several slightly detuned sawtooth waves per note, spread left and
  right: the classic big, shimmering synth), a sub bass, a plucky arpeggio, bell sparkles, a noise
  riser into the drop, and four-on-the-floor kick, claps and hi-hats.
- Quirky pop (Neon): a funky octave bass, syncopated kick, claps, cowbell, offbeat stabs, a laser
  zap, the station name as a one-word hook, a stutter ("o-o-one-oh-one...") and a tape-stop ending.
- Reverb: convolution with a burst of decaying noise.

Usage:
    python jingle.py                # Midnight Amp jingles -> samples/jingles/ (to listen to)
    python jingle.py --host pop     # (same rock band, Roxy's station and voice)
    python jingle.py --news         # the news segment's intro / separator / outro (Backstage Bulletin, Neon News)
    python jingle.py --use          # ...and put the picked ones (ON_AIR) on air: audio/jingles/ (PC show + phone app)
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


def imaging_voice(voice: RJVoice, text: str, bass: float = 1.0, bass_hz: float = 220) -> np.ndarray:
    """[bass]: how much low end to add (1.0 = about +6 dB below [bass_hz]: Mike's chesty announcer)."""
    audio, sr = voice.synth(text)
    v = to_sr(audio, sr)
    v = v + band(v, 0, bass_hz) * bass  # low-end boost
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
    def __init__(self, seconds: float, music_gain: float = 1.0):
        self.music_gain = music_gain  # pop is matched to rock's voice-over-music balance with this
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

    def layer(self, t: float, x: np.ndarray, gain: float = 1.0):
        """Any instrument on the music bus: mono (centre) or stereo (n, 2)."""
        if x.ndim == 1:
            x = np.stack([x, x], axis=1)
        for ch in (0, 1):
            self._add(self.guitar[:, ch], t, x[:, ch], gain)

    def drum(self, t: float, x: np.ndarray, gain: float = 1.0):
        self._add(self.drums, t, x, gain)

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
        music = (guitar + drums[:, None]) * self.music_gain
        talking = np.abs(self.voice) > 0.02
        self.stats = {  # for balancing a new style against the approved ones
            "voice_rms": float(np.sqrt((self.voice[talking] ** 2).mean())) if talking.any() else 0.0,
            "music_rms": float(np.sqrt((music ** 2).mean())),
        }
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



# ── Pop (Neon) ──────────────────────────────────────────────────────────────

POP_BPM = 118
POP_BEAT = 60 / POP_BPM
POP_MUSIC_GAIN = 1.5  # +3.5 dB: puts Roxy's voice-over-music balance level with Mike's approved jingles

# A minor pop: vi-IV-I-V style. Pad notes (Hz), sub-bass root, and arpeggio notes an octave up.
POP_CHORDS = {
    "Am": ((220.00, 261.63, 329.63), 110.00, (440.00, 523.25, 659.26, 523.25)),
    "F": ((174.61, 220.00, 261.63), 87.31, (349.23, 440.00, 523.25, 440.00)),
    "C": ((196.00, 261.63, 329.63), 65.41, (392.00, 523.25, 659.26, 523.25)),
    "G": ((196.00, 246.94, 293.66), 98.00, (392.00, 493.88, 587.33, 493.88)),
}


def _env(n: int, attack: float = 0.008, release: float = 0.08) -> np.ndarray:
    e = np.ones(n)
    a, r = min(int(attack * SR), n // 2), min(int(release * SR), n // 2)
    e[:a] = np.linspace(0, 1, a)
    e[n - r:] = np.linspace(1, 0, r)
    return e


def _saw(freq: float, n: int) -> np.ndarray:
    t = np.arange(n) / SR
    return ((t * freq + rng.random()) % 1) * 2 - 1


def supersaw(notes, seconds: float, voices: int = 5, detune: float = 0.011, bright: float = 5000) -> np.ndarray:
    """The big trance/pop synth: each note is several sawtooths a few cents apart, spread L/R."""
    n = int(seconds * SR)
    out = np.zeros((n, 2))
    for f in notes:
        for v in range(voices):
            spread = (v - (voices - 1) / 2) / ((voices - 1) / 2)  # -1..1
            wave = _saw(f * (1 + detune * spread), n)
            out[:, 0] += wave * (0.5 - 0.4 * spread)
            out[:, 1] += wave * (0.5 + 0.4 * spread)
    for c in (0, 1):
        out[:, c] = band(out[:, c], 150, bright)
    out *= _env(n, 0.01, 0.12)[:, None]
    return out / (np.abs(out).max() + 1e-9)


def sub_bass(freq: float, seconds: float) -> np.ndarray:
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t)  # 2nd harmonic: audible on small speakers
    return np.tanh(1.5 * x) * _env(n, 0.005, 0.04)


def pluck(freq: float, seconds: float = 0.22) -> np.ndarray:
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = _saw(freq, n) * 0.6 + np.sign(np.sin(2 * np.pi * freq * t)) * 0.4
    return band(x, 200, 4000) * np.exp(-t * 16) * _env(n, 0.002, 0.02)


def bell(freq: float, seconds: float = 1.6) -> np.ndarray:
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = (np.sin(2 * np.pi * freq * t) * np.exp(-t * 3)
         + 0.4 * np.sin(2 * np.pi * freq * 2.76 * t) * np.exp(-t * 6)  # bell-like (inharmonic) partials
         + 0.2 * np.sin(2 * np.pi * freq * 5.40 * t) * np.exp(-t * 10))
    return x * _env(n, 0.002, 0.1)


def clap() -> np.ndarray:
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    noise = band(rng.standard_normal(n), 900, 4000)
    bursts = sum(np.where(t >= d, np.exp(-(t - d) * 90), 0) for d in (0.0, 0.011, 0.022))  # several hands
    return noise * (bursts * 0.7 + np.where(t >= 0.03, np.exp(-(t - 0.03) * 20), 0) * 0.5)


def hat() -> np.ndarray:
    n = int(0.08 * SR)
    t = np.arange(n) / SR
    return band(rng.standard_normal(n), 7000) * np.exp(-t * 60)


def riser(seconds: float) -> np.ndarray:
    """White-noise swell into the drop."""
    n = int(seconds * SR)
    ramp = np.linspace(0, 1, n) ** 2.5
    return band(rng.standard_normal(n), 1500, 12000) * ramp


def pop_bar(m: Mix, t: float, chords: list[str], beats_each: float = 2, drums: bool = True, arp: bool = True,
            pad_gain: float = 0.55) -> float:
    """Chords from beat [t]: supersaw pad, sub bass, 16th-note arp, and (optionally) the dance beat.
    Returns the beat it ends on."""
    b = POP_BEAT
    for chord in chords:
        pad, root, arp_notes = POP_CHORDS[chord]
        m.layer(t * b, supersaw(pad, beats_each * b), pad_gain)
        m.layer(t * b, sub_bass(root, beats_each * b), 0.7)
        steps = int(beats_each * 4)
        for k in range(steps):
            at = (t + k / 4) * b
            if arp:
                m.layer(at, pluck(arp_notes[k % 4] * (2 if k % 8 >= 4 else 1)), 0.22)
            if drums:
                if k % 4 == 0:
                    m.drum(at, kick(), 1.0)
                if k % 4 == 2:
                    m.drum(at, hat(), 0.35)
                if k % 8 == 4:
                    m.drum(at, clap(), 0.6)
        t += beats_each
    return t


def pop_finish(m: Mix, t: float):
    """Final hit: Am stab, kick + clap, bells, left to ring out."""
    b = POP_BEAT
    pad, root, _ = POP_CHORDS["Am"]
    m.drum(t * b, kick(), 1.0)
    m.drum(t * b, clap(), 0.6)
    m.layer(t * b, supersaw(pad, 3 * b), 0.55)
    m.layer(t * b, sub_bass(root, 2 * b), 0.7)
    for k, f in enumerate((880.0, 1318.5, 1760.0)):
        m.layer((t + k * 0.25) * b, bell(f), 0.18)


def next_pop_beat(seconds: float) -> float:
    return float(np.ceil(seconds / POP_BEAT))


def jingle_drop(voice: RJVoice, name: str, freq: str, **vox) -> np.ndarray:
    """Arpeggio intro with a riser under the name -> the drop (beat, pads, bass) under the frequency ->
    final stab with bells. About 10 s."""
    v_name = imaging_voice(voice, f"This is {name}.", **vox)
    v_freq = delay(imaging_voice(voice, f"{freq} FM.", **vox), 0.254, 0.25, 2)  # delay on the beat (8th note)
    m = Mix(20, POP_MUSIC_GAIN)
    b = POP_BEAT
    m.layer(0, bell(880.0), 0.2)
    m.say(1.0 * b, v_name)
    drop = max(4.0, next_pop_beat(1.0 * b + len(v_name) / SR + 0.2))
    pop_bar(m, 0, ["Am"] * int(drop // 2), drums=False, pad_gain=0.0)  # arpeggio + bass only
    m.layer((drop - 3) * b, riser(3 * b), 0.35)
    end = pop_bar(m, drop, ["F", "C", "G", "Am", "F", "G"])
    m.say(drop * b + 0.05, v_freq)
    pop_finish(m, max(end, next_pop_beat(drop * b + 0.05 + len(v_freq) / SR)))
    return trim_tail(m.render(), 0.8)


def jingle_bounce(voice: RJVoice, name: str, freq: str, tagline: str, **vox) -> np.ndarray:
    """Straight in on the beat with name and frequency -> a breakdown (pads and bells, no drums) for the
    tagline -> riser and final stab. About 10 s."""
    v_id = imaging_voice(voice, f"You're on {name}. {freq} FM.", **vox)
    v_tag = delay(imaging_voice(voice, tagline, **vox), 0.254, 0.2, 2)
    m = Mix(20, POP_MUSIC_GAIN)
    b = POP_BEAT
    m.say(0.5 * b, v_id)
    chords = ["Am", "F", "C", "G"]
    groove_beats = max(8.0, next_pop_beat(0.5 * b + len(v_id) / SR + 0.3) // 2 * 2 + 2)
    t = pop_bar(m, 0, (chords * 4)[:int(groove_beats // 2)])
    # Breakdown: soft pads and bells, no drums, under the tagline
    m.say(t * b + 0.05, v_tag)
    brk = max(6.0, next_pop_beat(len(v_tag) / SR + 0.3) // 2 * 2)
    pop_bar(m, t, (["F", "G"] * 4)[:int(brk // 2)], drums=False, arp=False, pad_gain=0.35)
    for k in range(int(brk)):
        m.layer((t + k) * b, bell(POP_CHORDS[["F", "G"][int(k // 2) % 2]][2][k % 3] * 2, 1.0), 0.12)
    m.layer((t + brk - 2) * b, riser(2 * b), 0.35)
    pop_finish(m, t + brk)
    return trim_tail(m.render(), 0.8)


# ── Quirky pop (Neon): funky, choppy, playful ───────────────────────────────

FUNK_BPM = 124
FUNK_BEAT = 60 / FUNK_BPM
FUNK_MUSIC_GAIN = 2.2  # the groove is sparser than the pads: matched to Mike's approved voice-over-music balance


def trim(x: np.ndarray, threshold: float = 0.01, pad: float = 0.01) -> np.ndarray:
    """Cut the silence Kokoro leaves before and after a line."""
    loud = np.nonzero(np.abs(x) > threshold)[0]
    if not len(loud):
        return x
    p = int(pad * SR)
    return x[max(0, loud[0] - p):loud[-1] + p]


def faded(x: np.ndarray, ms: float = 6) -> np.ndarray:
    """Short fades at both ends, so a cut-up piece doesn't click."""
    x = x.copy()
    n = min(int(ms / 1000 * SR), len(x) // 2)
    x[:n] *= np.linspace(0, 1, n)
    x[len(x) - n:] *= np.linspace(1, 0, n)
    return x


def chop(x: np.ndarray, semitones: float) -> np.ndarray:
    """A vocal chop, pitched like a sampler: faster playback = higher (and shorter), chipmunk style."""
    ratio = 2 ** (semitones / 12)
    return faded(np.interp(np.arange(0, len(x) - 1, ratio), np.arange(len(x)), x))


def stutter(x: np.ndarray, piece: float = 0.085, times: int = 2) -> np.ndarray:
    """"O-o-one-oh-one...": repeat the first sliver of a line before playing all of it."""
    sliver = faded(x[:int(piece * SR)])
    gap = np.zeros(int(0.02 * SR))
    return np.concatenate([np.concatenate([sliver, gap]) for _ in range(times)] + [x])


def tape_stop(x: np.ndarray, seconds: float = 0.9) -> np.ndarray:
    """The playback slows to a halt (pitch sliding down), like pulling the plug on a tape deck."""
    n = int(seconds * SR)
    speed = np.linspace(1, 0, n) ** 1.3
    pos = np.cumsum(speed)
    pos = pos[pos < len(x) - 1]
    if x.ndim == 1:
        return np.interp(pos, np.arange(len(x)), x) * np.linspace(1, 0.3, len(pos))
    return np.stack([np.interp(pos, np.arange(len(x)), x[:, c]) for c in (0, 1)], axis=1) * np.linspace(1, 0.3, len(pos))[:, None]


def zap(seconds: float = 0.3) -> np.ndarray:
    """A laser zap: a tone diving from high to low."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    f = 180 + 2600 * np.exp(-t * 22)
    x = np.sign(np.sin(2 * np.pi * np.cumsum(f) / SR)) * 0.5 + np.sin(2 * np.pi * np.cumsum(f) / SR) * 0.5
    return band(x, 100, 6000) * np.exp(-t * 9)


def cowbell() -> np.ndarray:
    n = int(0.25 * SR)
    t = np.arange(n) / SR
    x = np.sign(np.sin(2 * np.pi * 587 * t)) + np.sign(np.sin(2 * np.pi * 845 * t))
    return band(x, 500, 4000) * np.exp(-t * 22) * 0.5


def funk_bass(freq: float, seconds: float) -> np.ndarray:
    """A short, rubbery synth-bass note: square + saw, plucked."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = np.sign(np.sin(2 * np.pi * freq * t)) * 0.5 + _saw(freq, n) * 0.5
    x = band(x, 50, 900 + 1500 * 0.5)
    return np.tanh(1.8 * x) * np.exp(-t * 7) * _env(n, 0.003, 0.02)


def stab(notes, seconds: float = 0.16) -> np.ndarray:
    """A short, bright synth stab (supersaw, cut off quickly)."""
    return supersaw(notes, seconds, voices=5, detune=0.009, bright=7500)


def funk_bar(m: Mix, t: float, chord: str, hook: bool = True) -> float:
    """One bar of the groove from beat [t]: syncopated kick, claps on 2 and 4, offbeat hats, a cowbell
    pickup, octave-jumping bass on the 16ths, and offbeat stabs. Returns the next bar's beat."""
    b = FUNK_BEAT
    pad, root, _ = POP_CHORDS[chord]
    root = root / 2 if root > 100 else root  # keep the bass low
    for k in (0, 0.75, 2, 2.5):
        m.drum((t + k) * b, kick(), 1.0)
    for k in (1, 3):
        m.drum((t + k) * b, clap(), 0.65)
    for k in (0.5, 1.5, 2.5, 3.5):
        m.drum((t + k) * b, hat(), 0.4)
    m.drum((t + 3.75) * b, cowbell(), 0.5)
    for k, octave in ((0, 1), (0.75, 2), (1.5, 1), (2, 1), (2.75, 2), (3.5, 1)):
        m.layer((t + k) * b, funk_bass(root * octave, 0.22), 0.8)
    if hook:
        for k in (0.5, 1.75, 2.5):
            m.layer((t + k) * b, stab(pad), 0.45)
    return t + 4


def funk_ending(m: Mix, t: float):
    """Big Am stab and a zap, then the whole thing tape-stops."""
    b = FUNK_BEAT
    pad, root, _ = POP_CHORDS["Am"]
    end = np.zeros((int(2.2 * b * SR), 2))
    hit = supersaw(pad, 2 * b, bright=7000) * 0.6
    end[:len(hit)] += hit
    bass = funk_bass(root / 2, 2 * b)
    end[:len(bass)] += bass[:, None] * 0.8
    m.layer(t * b, tape_stop(end, 2.2 * b), 1.0)
    m.drum(t * b, kick(), 1.0)
    m.drum(t * b, clap(), 0.65)
    m.layer(t * b, zap(), 0.35)


def neon_hook(voice: RJVoice, name: str, **vox) -> list[tuple[float, np.ndarray]]:
    """The hook: the station name, said once on the beat, as (beat offset, clip). (Chopping it into
    "Ne... Ne... Neon!" sounded odd in a TTS voice, so it's one natural word; chop() is still here.)"""
    word = trim(imaging_voice(voice, f"{name}!", **vox))
    return [(1.0, word)]


def jingle_zap(voice: RJVoice, name: str, freq: str, **vox) -> np.ndarray:
    """Zap -> 'Neon!' hook on the groove -> 'O-o-one-oh-one point five FM' -> hook again ->
    tape stop. About 10 s."""
    hook = neon_hook(voice, name, **vox)
    v_freq = stutter(trim(imaging_voice(voice, f"{freq} FM!", **vox)))
    m = Mix(20, FUNK_MUSIC_GAIN)
    b = FUNK_BEAT
    m.layer(0, zap(), 0.35)
    t = funk_bar(m, 0, "Am", hook=False)
    for off, clip in hook:
        m.say((0.5 + off) * b, clip)
    m.say(t * b + 0.03, v_freq)
    bars = max(1, int(np.ceil((len(v_freq) / SR + 0.2) / (4 * b))))
    for chord in (["F", "C", "G"] * 2)[:bars]:
        t = funk_bar(m, t, chord)
    t = funk_bar(m, t, "G")
    for off, clip in hook:
        m.say((t - 4 + 1 + off) * b, clip)
    funk_ending(m, t)
    return trim_tail(m.render(), 0.5)


def jingle_funk(voice: RJVoice, name: str, freq: str, tagline: str, **vox) -> np.ndarray:
    """Hook first, then 'You're on Neon, one-oh-one point five FM', a cowbell-and-bass break for the
    tagline, the hook once more, and the tape stop. About 10 s."""
    hook = neon_hook(voice, name, **vox)
    v_id = trim(imaging_voice(voice, f"You're on {name}. {freq} FM.", **vox))
    v_tag = trim(imaging_voice(voice, tagline, **vox))
    m = Mix(20, FUNK_MUSIC_GAIN)
    b = FUNK_BEAT
    for off, clip in hook:
        m.say(off * b, clip)
    m.layer(1.5 * b, zap(), 0.3)
    t = 2.0  # the hook is a pickup into the groove
    m.say(t * b + 0.03, v_id)
    bars = max(1, int(np.ceil((len(v_id) / SR + 0.2) / (4 * b))))
    for chord in (["Am", "F", "C", "G"] * 2)[:bars]:
        t = funk_bar(m, t, chord)
    # Break: just bass, cowbell and hats under the tagline
    m.say(t * b + 0.03, v_tag)
    for k in range(4):
        m.drum((t + k + 0.5) * b, hat(), 0.4)
        m.layer((t + k) * b, funk_bass(55.0 if k % 2 == 0 else 110.0, 0.3), 0.8)
    m.drum((t + 3) * b, cowbell(), 0.5)
    m.drum((t + 3.5) * b, cowbell(), 0.5)
    t += 4
    for off, clip in hook:
        m.say((t - 1.5 + off) * b, clip)
    funk_ending(m, t + 0.5)
    return trim_tail(m.render(), 0.5)


# ── News segment pieces: intro, separator between stories, outro (bed comes later) ─────────────

NEWS_NAMES = {"rock": "Backstage Bulletin", "pop": "Neon News"}


def ticks(seconds: float, rate: float, pitch: float = 2400, gain: float = 1.0, grow: bool = True) -> np.ndarray:
    """A news-wire "teletype" pulse: short clicky ticks at [rate] per second, getting louder if [grow]."""
    n = int(seconds * SR)
    out = np.zeros(n)
    tick_n = int(0.018 * SR)
    t = np.arange(tick_n) / SR
    tick = (np.sin(2 * np.pi * pitch * t) * 0.6 + rng.standard_normal(tick_n) * 0.4) * np.exp(-t * 260)
    k = 0
    while True:
        i = int(k / rate * SR)
        if i + tick_n > n:
            break
        level = (0.35 + 0.65 * i / n) if grow else 1.0
        accent = 1.0 if k % 4 == 0 else 0.6
        out[i:i + tick_n] += tick * level * accent * gain
        k += 1
    return band(out, 600, 9000)


def whoosh(seconds: float = 0.6, rising: bool = True) -> np.ndarray:
    """A swept noise "whoosh": a band of noise sliding up (or down) and swelling, built in short chunks."""
    n = int(seconds * SR)
    noise = rng.standard_normal(n)
    out = np.zeros(n)
    chunk = int(0.03 * SR)
    for i in range(0, n, chunk):
        x = i / n
        pos = x if rising else 1 - x
        centre = 300 * (40 ** pos)  # 300 Hz -> 12 kHz
        seg = band(noise[i:i + 2 * chunk], centre / 2, centre * 2)[:chunk]
        out[i:i + len(seg)] += seg * np.sin(np.pi * x)  # swell in and out
    return out / (np.abs(out).max() + 1e-9)


def short_cut(x: np.ndarray, seconds: float = 1.6, fade: float = 0.35) -> np.ndarray:
    """Cut a sting to [seconds], fading out the last [fade] seconds (a separator must be quick)."""
    x = x[:int(seconds * SR)].copy()
    n = min(int(fade * SR), len(x))
    x[-n:] *= np.linspace(1, 0, n)[:, None]
    return x


# News-bulletin instruments: these should sound like a real news sting, not like the station jingles.

NEWS_BPM = 132
NEWS_BEAT = 60 / NEWS_BPM
# Minor-key news cadence (i - VI - V) per station: (chord notes, ostinato root). Rock darker and lower.
NEWS_KEYS = {
    "rock": {"i": (146.83, 174.61, 220.00), "VI": (116.54, 146.83, 174.61), "V": (110.00, 138.59, 164.81),
             "root": 73.42, "major": (146.83, 185.00, 220.00)},          # D minor, ends on D major
    "pop": {"i": (164.81, 196.00, 246.94), "VI": (130.81, 164.81, 196.00), "V": (123.47, 155.56, 185.00),
            "root": 82.41, "major": (164.81, 207.65, 246.94)},           # E minor, ends on E major
}


def brass(notes, seconds: float, swell: float = 0.08) -> np.ndarray:
    """A synth-brass chord: detuned saws whose tone opens up as the note swells in (a fanfare stab)."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = sum(_saw(f * d, n) for f in notes for d in (0.997, 1.003))
    dark, bright = band(x, 80, 900), band(x, 80, 4500)
    env = np.minimum(t / swell, 1.0)
    out = dark * (1 - env * 0.7) + bright * env * 0.7
    out *= np.minimum(t / swell, 1.0) * _env(n, 0.005, 0.25)
    return out / (np.abs(out).max() + 1e-9)


def string_stab(freq: float, seconds: float = 0.12) -> np.ndarray:
    """One short staccato string note (the urgent repeated pulse under a news intro)."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = _saw(freq, n) * 0.7 + _saw(freq * 1.004, n) * 0.5
    return band(x, 180, 3500) * np.exp(-t * 22) * _env(n, 0.004, 0.02)


def timpani(freq: float = 65.0, seconds: float = 1.4) -> np.ndarray:
    n = int(seconds * SR)
    t = np.arange(n) / SR
    f = freq * (1 + 0.04 * np.exp(-t * 18))  # the head's pitch settles after the strike
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR) + 0.35 * np.sin(2 * np.pi * np.cumsum(f * 1.5) / SR)
    thump = band(rng.standard_normal(n), 60, 900) * np.exp(-t * 40) * 0.4
    return (tone * np.exp(-t * 2.6) + thump) * _env(n, 0.002, 0.1)


def beep(freq: float = 1100.0, seconds: float = 0.07) -> np.ndarray:
    """A clean Morse / teletype beep."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    return np.sin(2 * np.pi * freq * t) * _env(n, 0.004, 0.006)


def chime(freq: float, seconds: float = 1.6) -> np.ndarray:
    """A soft news chime (round sine with a few harmonics), the 'ba-dum' between stories."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t) * np.exp(-t * 4) \
        + 0.12 * np.sin(6 * np.pi * freq * t) * np.exp(-t * 6)
    return x * np.exp(-t * 2.2) * _env(n, 0.003, 0.08)


def cymbal_swell(seconds: float) -> np.ndarray:
    """A reversed cymbal: swells up into the hit."""
    c = crash()[:int(seconds * SR)]
    return c[::-1] * 1.2


def morse(m: Mix, t: float, pattern: str = "-.-. ..", freq: float = 1100.0, unit: float = 0.07, gain: float = 0.25):
    """Morse-style beeps from [t]: '.' short, '-' long, ' ' gap. Returns when it ends."""
    for sym in pattern:
        if sym == ".":
            m.layer(t, beep(freq, unit), gain); t += unit * 2
        elif sym == "-":
            m.layer(t, beep(freq, unit * 3), gain); t += unit * 4
        else:
            t += unit * 2
    return t


def news_intro(voice: RJVoice, key: str, name: str, **vox) -> np.ndarray:
    """Morse beeps -> an urgent staccato string pulse with timpani over a minor cadence, a reversed cymbal
    swelling into a brass + timpani hit, and the bulletin's name over the ring-out. About 5 s."""
    k = NEWS_KEYS[key]
    b = NEWS_BEAT
    m = Mix(10, 1.4)
    start = morse(m, 0.0, "-.-. ..", freq=1100 if key == "rock" else 1320) + 0.05
    # One bar of sixteenth-note string pulse: i i | VI V (pulse on the root, octave jumps on the beat)
    chords = ["i", "i", "VI", "V"]
    for beat in range(4):
        chord = k[chords[beat]]
        for sixteenth in range(4):
            note = chord[0] / 2 * (2 if sixteenth == 0 else 1)
            m.layer(start + (beat + sixteenth / 4) * b, string_stab(note), 0.34 + 0.05 * beat)
        if beat % 2 == 0:
            m.drum(start + beat * b, timpani(k["root"] * (1 if beat < 2 else 1.5)), 0.7 if key == "rock" else 0.45)
        if beat >= 2:
            m.layer(start + beat * b, brass(k[chords[beat]], 1 * b, swell=0.2), 0.25)
    hit = start + 4 * b
    m.layer(hit - 1.2, cymbal_swell(1.2), 0.5)
    m.layer(hit, brass(k["i"], 4 * b, swell=0.04), 0.6)
    m.drum(hit, timpani(k["root"], 2.0), 1.0)
    m.drum(hit, crash(), 0.35)
    m.say(hit + 0.1, trim(imaging_voice(voice, f"{name}.", **vox)))
    return short_cut(trim_tail(m.render(), 0.7), 5.5, 0.8)


def news_separator(key: str) -> np.ndarray:
    """Between stories: a two-tone news chime ('ba-dum', a rising fourth) over a soft timpani tap."""
    k = NEWS_KEYS[key]
    m = Mix(4, 1.4)
    top = k["i"][2] * 4  # high, clear
    m.layer(0.0, chime(top * 0.75), 0.35)
    m.layer(0.22, chime(top), 0.35)
    m.drum(0.0, timpani(k["root"], 1.0), 0.35)
    return short_cut(m.render(), 1.5, 0.45)


def news_outro(key: str) -> np.ndarray:
    """Close of the bulletin: one bar of the pulse, then the cadence resolves to a major brass chord."""
    k = NEWS_KEYS[key]
    b = NEWS_BEAT
    m = Mix(8, 1.4)
    for beat in range(2):
        chord = k["VI"] if beat < 1 else k["V"]
        for sixteenth in range(4):
            m.layer((beat + sixteenth / 4) * b, string_stab(chord[0] / 2 * (2 if sixteenth == 0 else 1)), 0.35)
    m.layer(1 * b, brass(k["V"], 1 * b, swell=0.2), 0.3)
    m.layer(2 * b - 0.9, cymbal_swell(0.9), 0.4)
    m.layer(2 * b, brass(k["major"], 4 * b, swell=0.04), 0.6)
    m.drum(2 * b, timpani(k["root"], 2.0), 1.0 if key == "rock" else 0.7)
    m.layer(2 * b, chime(k["major"][2] * 4, 2.0), 0.15)
    return short_cut(trim_tail(m.render(), 0.8), 3.5, 1.0)


def rock_news_intro(voice: RJVoice) -> np.ndarray:
    return news_intro(voice, "rock", NEWS_NAMES["rock"])


def rock_news_separator() -> np.ndarray:
    return news_separator("rock")


def rock_news_outro() -> np.ndarray:
    return news_outro("rock")


def pop_news_intro(voice: RJVoice, **vox) -> np.ndarray:
    return news_intro(voice, "pop", NEWS_NAMES["pop"], **vox)


def pop_news_separator() -> np.ndarray:
    return news_separator("pop")


def pop_news_outro() -> np.ndarray:
    return news_outro("pop")


# The jingles picked for air (user): `--use` writes only these to audio/jingles/.
ON_AIR = {"rock": ("slam", "chug"), "pop": ("zap", "bounce")}


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    s = host.station
    if host.key == "pop":
        # Roxy: a touch slower, barely deeper, gentle low end (her voice doesn't need Mike's chest).
        voice = RJVoice(host.voice, host.voice_speed * 0.95, host.voice_pitch * 0.98)
        vox = {"bass": 0.4, "bass_hz": 260}
    else:
        # Imaging voice: the host's voice, deeper and slower than on air.
        voice = RJVoice(host.voice, host.voice_speed * 0.92, host.voice_pitch * 0.92)
        vox = {}
    out = "audio/jingles" if "--use" in sys.argv else "samples/jingles"
    if "--news" in sys.argv and "--use" in sys.argv:
        out = "audio/news"  # kept apart from audio/jingles, or the station-ID rotation would pick them up
    os.makedirs(out, exist_ok=True)
    slug = s.name.lower().replace(" ", "_")
    if "--news" in sys.argv:  # the news segment's pieces: intro, separator, outro
        if host.key == "pop":
            jingles = [("news_intro", lambda: pop_news_intro(voice, **vox)),
                       ("news_separator", pop_news_separator), ("news_outro", pop_news_outro)]
        else:
            jingles = [("news_intro", lambda: rock_news_intro(voice)),
                       ("news_separator", rock_news_separator), ("news_outro", rock_news_outro)]
    elif host.key == "pop":
        jingles = [
            ("drop", lambda: jingle_drop(voice, s.name, s.frequency_spoken, **vox)),
            ("bounce", lambda: jingle_bounce(voice, s.name, s.frequency_spoken, s.taglines[0], **vox)),
            ("zap", lambda: jingle_zap(voice, s.name, s.frequency_spoken, **vox)),
            ("funk", lambda: jingle_funk(voice, s.name, s.frequency_spoken, s.taglines[0], **vox)),
        ]
    else:
        jingles = [
            ("slam", lambda: jingle_slam(voice, s.name, s.frequency_spoken)),
            ("chug", lambda: jingle_chug(voice, s.name, s.frequency_spoken, s.taglines[0])),
        ]
    if "--use" in sys.argv and "--news" not in sys.argv:  # only the ones picked for air
        jingles = [(label, make) for label, make in jingles if label in ON_AIR[host.key]]
    for label, make in jingles:
        audio = make()
        path = f"{out}/{slug}_{label.replace('news_', '') if out == 'audio/news' else label}.wav"
        sf.write(path, audio, SR)
        print(f"{path}  ({len(audio) / SR:.1f}s)")


if __name__ == "__main__":
    main()
