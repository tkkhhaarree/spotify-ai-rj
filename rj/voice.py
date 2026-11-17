"""The RJ's voice: local text-to-speech with Kokoro (82M-parameter model, runs on CPU via ONNX).

A voice in Kokoro is a "style vector" (one 256-number embedding per text length) that tells
the model how to sound. Because voices are just vectors, we can blend them, e.g.
"am_onyx:70,am_michael:30" = 70% Onyx + 30% Michael.

Pitch: Kokoro has no pitch control, so we deepen the voice ourselves by resampling:
stretching the waveform by 1/pitch lowers the pitch *and* slows it down, so we ask Kokoro
to speak faster by the same factor to cancel the slowdown.
"""

import os

import numpy as np
from kokoro_onnx import Kokoro

MODEL_DIR = "models"


class RJVoice:
    def __init__(self, voice: str | None = None, speed: float | None = None, pitch: float | None = None,
                 model: str | None = None, threads: int | None = None, kokoro: Kokoro | None = None):
        # model: which Kokoro file (RJ_KOKORO_MODEL, default the full-precision one; also .fp16 / .int8).
        # threads: CPU threads for the model (default: onnxruntime's choice, all cores).
        # kokoro: an already-loaded model to share (the web demo voices three hosts with one model, ~300 MB).
        model = model or os.environ.get("RJ_KOKORO_MODEL", "kokoro-v1.0.onnx")
        if kokoro is not None:
            self.kokoro = kokoro
        elif threads:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = threads
            session = ort.InferenceSession(f"{MODEL_DIR}/{model}", opts, providers=["CPUExecutionProvider"])
            self.kokoro = Kokoro.from_session(session, f"{MODEL_DIR}/voices-v1.0.bin")
        else:
            self.kokoro = Kokoro(f"{MODEL_DIR}/{model}", f"{MODEL_DIR}/voices-v1.0.bin")
        self.voice_spec = voice or os.environ.get("RJ_ROCK_VOICE", "am_michael")
        self.speed = speed or float(os.environ.get("RJ_ROCK_VOICE_SPEED", "1.20"))  # <1 = more relaxed delivery
        self.pitch = pitch or float(os.environ.get("RJ_ROCK_VOICE_PITCH", "1.0"))  # <1 = deeper
        self.gain = float(os.environ.get("RJ_VOICE_GAIN", "1.2"))  # 1.2 = 20% louder
        self.style = self._blend(self.voice_spec)

    def _blend(self, spec: str) -> np.ndarray:
        parts = []
        for item in spec.split(","):
            name, _, weight = item.strip().partition(":")
            parts.append((self.kokoro.get_voice_style(name), float(weight or 1)))
        total = sum(w for _, w in parts)
        return sum(style * (w / total) for style, w in parts)

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        speed = min(max(self.speed / self.pitch, 0.5), 2.0)
        audio, sr = self.kokoro.create(text, voice=self.style, speed=speed, lang="en-us")
        if self.pitch != 1.0:
            n_out = int(len(audio) / self.pitch)
            audio = np.interp(np.linspace(0, len(audio) - 1, n_out), np.arange(len(audio)), audio)
        return self._louder(audio).astype(np.float32), sr

    def _louder(self, audio: np.ndarray) -> np.ndarray:
        """Apply RJ_VOICE_GAIN. Any rare peak that would clip is rounded off gently (soft limiting)
        instead of crackling; normal speech never gets near it at moderate gains."""
        audio = audio * self.gain
        knee = 0.9
        over = np.abs(audio) > knee
        if over.any():
            excess = np.abs(audio[over]) - knee
            audio[over] = np.sign(audio[over]) * (knee + (1 - knee) * np.tanh(excess / (1 - knee)))
        return audio

    # sounddevice is imported only to play out loud (a server has no sound card, and no PortAudio).
    @staticmethod
    def play(audio: np.ndarray, sr: int) -> None:
        import sounddevice as sd
        sd.play(audio, sr)
        sd.wait()

    @staticmethod
    def start(audio: np.ndarray, sr: int) -> float:
        """Start playing in the background; returns the clip length in seconds."""
        import sounddevice as sd
        sd.play(audio, sr)
        return len(audio) / sr
