"""Lighter Kokoro models: are they faster and smaller, and do they sound worse?

Voices the same RJ lines with the full model (fp32), half precision (fp16) and 8-bit (int8), each in a
fresh process so memory is measured cleanly, using 2 CPU threads like the phone. Prints load time,
speed (x real time), peak memory, and how far each version's audio drifts from the full model's, and
saves every clip to samples/lightweight/ to compare by ear.

Usage:
    python tts_lightweight.py
"""

import ctypes
import json
import os
import subprocess
import sys
import time

MODELS = ["kokoro-v1.0.onnx", "kokoro-v1.0.fp16.onnx", "kokoro-v1.0.int8.onnx"]
LINES = [
    "Eight fifty-two on a Friday night, and somebody just got knocked down and got back up again, which is "
    "more than I can say for most of my Friday nights.",
    "You're on Neon, one-oh-one point five, and if you touch that dial I will weep openly. Dramatically. "
    "For hours. Actually, I'd be fine, I'd just sulk with snacks.",
]
THREADS = 2  # like the phone (RJVoice.kt NUM_THREADS)


def peak_memory_mb() -> float:
    """Peak working set of this process (Windows)."""
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                           "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                           "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
    c = Counters()
    c.cb = ctypes.sizeof(c)
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PeakWorkingSetSize / 2 ** 20


def run_one(model: str) -> None:
    """Child process: load one model, voice every line for both hosts, report as JSON."""
    import soundfile as sf
    from rj import hosts
    from rj.voice import RJVoice
    os.makedirs("samples/lightweight", exist_ok=True)
    tag = model.replace("kokoro-v1.0", "").replace(".onnx", "").strip(".") or "fp32"
    result = {"model": tag, "size_mb": os.path.getsize(f"models/{model}") / 2 ** 20, "clips": []}
    t0 = time.perf_counter()
    voices = {k: RJVoice(h.voice, h.voice_speed, h.voice_pitch, model=model, threads=THREADS)
              for k, h in hosts.HOSTS.items()}
    result["load_s"] = time.perf_counter() - t0
    synth_s = audio_s = 0.0
    for key, voice in voices.items():
        for i, line in enumerate(LINES):
            t0 = time.perf_counter()
            audio, sr = voice.synth(line)
            synth_s += time.perf_counter() - t0
            audio_s += len(audio) / sr
            path = f"samples/lightweight/{key}_{i + 1}_{tag}.wav"
            sf.write(path, audio, sr)
            result["clips"].append(path)
    result["x_real_time"] = audio_s / synth_s
    result["peak_mb"] = peak_memory_mb()
    print(json.dumps(result))


def drift(ref_path: str, path: str) -> tuple[float, float, float]:
    """How a clip differs from the full model's, in ways that survive slightly different timing:
    length change (%), overall tone (average spectrum difference, dB) and hiss (energy above 8 kHz
    relative to the reference, dB; positive = noisier)."""
    import numpy as np
    import soundfile as sf

    def avg_spectrum(x):
        frames = np.lib.stride_tricks.sliding_window_view(x, 2048)[::512] * np.hanning(2048)
        power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
        loud = power.sum(axis=1) > power.sum(axis=1).max() * 1e-3  # frames with speech in them
        return 10 * np.log10(power[loud].mean(axis=0) + 1e-12)

    a, sr = sf.read(ref_path)
    b, _ = sf.read(path)
    length = (len(b) - len(a)) / len(a) * 100
    sa, sb = avg_spectrum(a), avg_spectrum(b)
    f = np.fft.rfftfreq(2048, 1 / sr)
    speech = (f > 80) & (f < 8000)
    tone = float(np.abs(sa - sb)[speech].mean())
    high = f >= 8000
    hiss = float(10 * np.log10((10 ** (sb[high] / 10)).sum() / (10 ** (sa[high] / 10)).sum()))
    return length, tone, hiss


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    if len(sys.argv) > 2 and sys.argv[1] == "--one":
        return run_one(sys.argv[2])
    results = []
    for model in MODELS:
        out = subprocess.run([sys.executable, __file__, "--one", model], capture_output=True, text=True)
        if out.returncode:
            print(f"{model}: failed\n{out.stderr[-1500:]}")
            continue
        results.append(json.loads(out.stdout.strip().splitlines()[-1]))
    print(f"{'model':6s} {'file':>8s} {'load':>6s} {'speed':>10s} {'peak RAM':>9s}   vs fp32, per clip: length / tone / hiss")
    for r in results:
        drifts = [drift(ref, clip) for ref, clip in zip(results[0]["clips"], r["clips"])]
        d = "  ".join(f"{l:+.1f}% {t:.1f}dB {h:+.1f}dB" for l, t, h in drifts) if r is not results[0] else "(reference)"
        print(f"{r['model']:6s} {r['size_mb']:6.0f}MB {r['load_s']:5.1f}s {r['x_real_time']:8.1f}x  "
              f"{r['peak_mb']:7.0f}MB   {d}")
    print("\nClips: samples/lightweight/<host>_<line>_<model>.wav")


if __name__ == "__main__":
    main()
