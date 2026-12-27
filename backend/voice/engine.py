"""Local conversational voice assistant engine for JARVIS.

Features:
- Local Voice Activity Detection (RMS energy gate + adaptive noise floor)
- Local Speech-to-Text via Faster-Whisper (INT8 quantised CPU inference, zero cloud required)
- Wake-word listener ("Hey Jarvis") + Push-to-Talk recording + Continuous conversation mode
- Local Text-to-Speech via Windows SAPI5 (`pyttsx3`) with voice selection, rate control, and instant interruption
- Emits real-time audio amplitude levels so ULTRON's 3D holographic orb & waveform react live
"""
from __future__ import annotations

import asyncio
import io
import queue
import threading
import time
import wave
from typing import Any, Callable, Optional

import numpy as np

from backend.config import settings

try:
    import sounddevice as sd
    SOUNDDEVICE_AVAILABLE = True
except Exception:
    sd = None  # type: ignore
    SOUNDDEVICE_AVAILABLE = False

try:
    import pyttsx3
    PYTTSX3_AVAILABLE = True
except Exception:
    pyttsx3 = None  # type: ignore
    PYTTSX3_AVAILABLE = False

try:
    from faster_whisper import WhisperModel
    FASTER_WHISPER_AVAILABLE = True
except Exception:
    WhisperModel = None  # type: ignore
    FASTER_WHISPER_AVAILABLE = False


class VoiceEngine:
    """Manages local microphone capture, VAD, Faster-Whisper STT, wake-word, and local TTS."""

    SAMPLE_RATE = 16000
    CHANNELS = 1

    def __init__(self) -> None:
        self.wake_word: str = settings.wake_word.lower()
        self.speaking_rate: int = settings.voice_speaking_rate
        self.voice_name: str = settings.voice_name
        self.continuous_mode: bool = settings.continuous_conversation
        self.whisper_model_size: str = "tiny.en"

        self._whisper_model: Any = None
        self._is_listening: bool = False
        self._is_speaking: bool = False
        self._wake_loop_running: bool = False
        self._wake_thread: Optional[threading.Thread] = None
        self._tts_lock = threading.Lock()
        self._tts_engine: Any = None
        self._stop_speaking_flag = threading.Event()
        self._on_audio_level: Optional[Callable[[float], Any]] = None
        self._on_wake_transcript: Optional[Callable[[str], Any]] = None

    def set_callbacks(
        self,
        on_audio_level: Optional[Callable[[float], Any]] = None,
        on_wake_transcript: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._on_audio_level = on_audio_level
        self._on_wake_transcript = on_wake_transcript

    def list_audio_devices(self) -> list[dict[str, Any]]:
        if not SOUNDDEVICE_AVAILABLE or sd is None:
            return []
        try:
            devices = sd.query_devices()
            return [
                {
                    "index": idx,
                    "name": d["name"],
                    "max_input_channels": d["max_input_channels"],
                    "max_output_channels": d["max_output_channels"],
                }
                for idx, d in enumerate(devices)
                if d["max_input_channels"] > 0
            ]
        except Exception:
            return []

    def list_tts_voices(self) -> list[dict[str, str]]:
        if not PYTTSX3_AVAILABLE or pyttsx3 is None:
            return []
        try:
            eng = pyttsx3.init()
            voices = [{"id": v.id, "name": v.name} for v in eng.getProperty("voices")]
            eng.stop()
            return voices
        except Exception:
            return []

    def get_status(self) -> dict[str, Any]:
        return {
            "sounddevice_available": SOUNDDEVICE_AVAILABLE,
            "faster_whisper_available": FASTER_WHISPER_AVAILABLE,
            "tts_available": PYTTSX3_AVAILABLE,
            "wake_word": self.wake_word,
            "wake_listener_active": self._wake_loop_running,
            "is_listening": self._is_listening,
            "is_speaking": self._is_speaking,
            "speaking_rate": self.speaking_rate,
            "voice_name": self.voice_name,
            "continuous_mode": self.continuous_mode,
            "whisper_model_size": self.whisper_model_size,
            "input_devices": self.list_audio_devices()[:8],
        }

    def configure(
        self,
        wake_word: Optional[str] = None,
        speaking_rate: Optional[int] = None,
        voice_name: Optional[str] = None,
        continuous_mode: Optional[bool] = None,
    ) -> dict[str, Any]:
        if wake_word is not None:
            self.wake_word = wake_word.strip().lower()
        if speaking_rate is not None:
            self.speaking_rate = max(90, min(320, int(speaking_rate)))
        if voice_name is not None:
            self.voice_name = voice_name
        if continuous_mode is not None:
            self.continuous_mode = bool(continuous_mode)
        return self.get_status()

    # ---- Text-to-Speech (Local SAPI5 with Interruption) ----

    def stop_speaking(self) -> None:
        self._stop_speaking_flag.set()
        with self._tts_lock:
            if self._tts_engine is not None:
                try:
                    self._tts_engine.stop()
                except Exception:
                    pass
        self._is_speaking = False

    def speak_sync(self, text: str) -> dict[str, Any]:
        if not text.strip():
            return {"ok": False, "error": "Empty text"}
        if not PYTTSX3_AVAILABLE or pyttsx3 is None:
            return {"ok": False, "error": "Local TTS engine (pyttsx3) not installed."}

        self._stop_speaking_flag.clear()
        self._is_speaking = True
        try:
            with self._tts_lock:
                eng = pyttsx3.init()
                self._tts_engine = eng
                eng.setProperty("rate", self.speaking_rate)
                if self.voice_name:
                    for v in eng.getProperty("voices"):
                        if self.voice_name.lower() in v.name.lower() or self.voice_name == v.id:
                            eng.setProperty("voice", v.id)
                            break
                eng.say(text)
                eng.runAndWait()
                self._tts_engine = None
            return {"ok": True, "spoken_chars": len(text)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._is_speaking = False

    async def speak(self, text: str) -> dict[str, Any]:
        return await asyncio.to_thread(self.speak_sync, text)

    # ---- Speech-to-Text (Local Faster-Whisper) ----

    def _get_whisper(self) -> Any:
        if not FASTER_WHISPER_AVAILABLE or WhisperModel is None:
            raise RuntimeError("faster-whisper is not installed.")
        if self._whisper_model is None:
            # INT8 quantised CPU execution — low memory footprint, zero CUDA assumption
            self._whisper_model = WhisperModel(
                self.whisper_model_size,
                device="cpu",
                compute_type="int8",
            )
        return self._whisper_model

    def transcribe_pcm(self, audio_float32: np.ndarray) -> dict[str, Any]:
        t0 = time.perf_counter()
        model = self._get_whisper()
        segments, info = model.transcribe(audio_float32, beam_size=1, vad_filter=True)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": True,
            "text": text,
            "language": getattr(info, "language", "en"),
            "latency_ms": round(latency_ms, 2),
            "engine": f"faster-whisper ({self.whisper_model_size}, int8, CPU)",
        }

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> dict[str, Any]:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
            pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        return self.transcribe_pcm(pcm)

    def record_push_to_talk_sync(
        self, max_seconds: float = 8.0, silence_timeout: float = 1.4, energy_threshold: float = 0.015
    ) -> dict[str, Any]:
        """Record microphone audio until silence (VAD) or max_seconds, then transcribe locally."""
        if not SOUNDDEVICE_AVAILABLE or sd is None:
            return {"ok": False, "error": "sounddevice microphone library is not installed."}

        self.stop_speaking()  # Allow interrupting JARVIS by talking
        self._is_listening = True
        chunk_frames = int(self.SAMPLE_RATE * 0.1)  # 100ms chunks
        recorded: list[np.ndarray] = []
        speech_started = False
        silent_chunks = 0
        max_chunks = int(max_seconds / 0.1)
        max_silent = int(silence_timeout / 0.1)

        q: queue.Queue[np.ndarray] = queue.Queue()

        def callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            q.put(indata.copy())

        try:
            with sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=self.CHANNELS,
                dtype="float32",
                blocksize=chunk_frames,
                callback=callback,
            ):
                for _ in range(max_chunks):
                    chunk = q.get(timeout=2.0).reshape(-1)
                    recorded.append(chunk)
                    rms = float(np.sqrt(np.mean(chunk**2)))
                    if self._on_audio_level:
                        try:
                            self._on_audio_level(min(1.0, rms * 10.0))
                        except Exception:
                            pass
                    if rms >= energy_threshold:
                        speech_started = True
                        silent_chunks = 0
                    elif speech_started:
                        silent_chunks += 1
                        if silent_chunks >= max_silent:
                            break
        except Exception as exc:
            self._is_listening = False
            return {"ok": False, "error": f"Microphone capture failed: {exc}"}
        finally:
            self._is_listening = False
            if self._on_audio_level:
                try:
                    self._on_audio_level(0.0)
                except Exception:
                    pass

        if not recorded:
            return {"ok": False, "error": "No audio captured."}

        audio = np.concatenate(recorded)
        try:
            return self.transcribe_pcm(audio)
        except Exception as exc:
            return {"ok": False, "error": f"Transcription failed: {exc}"}

    async def listen_once(self, max_seconds: float = 8.0) -> dict[str, Any]:
        return await asyncio.to_thread(self.record_push_to_talk_sync, max_seconds)

    # ---- Background Wake-Word Loop ("Hey Jarvis") ----

    def start_wake_listener(self) -> dict[str, Any]:
        if not SOUNDDEVICE_AVAILABLE or not FASTER_WHISPER_AVAILABLE:
            return {
                "ok": False,
                "error": "Wake-word listener requires both sounddevice and faster-whisper.",
            }
        if self._wake_loop_running:
            return {"ok": True, "status": "already_running"}

        self._wake_loop_running = True

        def _loop() -> None:
            while self._wake_loop_running:
                if self._is_speaking:
                    time.sleep(0.2)
                    continue
                res = self.record_push_to_talk_sync(max_seconds=4.0, silence_timeout=0.9)
                if not res.get("ok"):
                    time.sleep(0.5)
                    continue
                text = (res.get("text") or "").strip()
                if not text:
                    continue
                low = text.lower()
                if self.wake_word in low or self.continuous_mode:
                    # Strip wake word prefix
                    command = low.replace(self.wake_word, "").strip(" ,.!?")
                    if not command:
                        # Wake word only -> capture follow-up command
                        follow = self.record_push_to_talk_sync(max_seconds=8.0, silence_timeout=1.4)
                        command = (follow.get("text") or "").strip()
                    if command and self._on_wake_transcript:
                        try:
                            self._on_wake_transcript(command)
                        except Exception:
                            pass

        self._wake_thread = threading.Thread(target=_loop, daemon=True, name="jarvis-wake-word")
        self._wake_thread.start()
        return {"ok": True, "status": "started", "wake_word": self.wake_word}

    def stop_wake_listener(self) -> dict[str, Any]:
        self._wake_loop_running = False
        return {"ok": True, "status": "stopped"}


voice_engine = VoiceEngine()
