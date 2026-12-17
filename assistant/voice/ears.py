"""NEMESIS ears: wake-word listening and speech-to-text.

Contains :class:`AudioListener` (a continuous background mic thread that
detects the wake word and also registers a global ctrl+alt+n hotkey) and
:class:`STT` (speech-to-text that records from the default mic).

All third-party dependencies (sounddevice, vosk, requests, speech_recognition,
numpy) are optional: every import is guarded so this module imports on a bare
Python install and each feature degrades gracefully when its dependency is
missing.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import math
import threading
import time
import zipfile
from typing import Callable

from assistant.config import DEFAULT_WAKE_WORD, MODELS_DIR, AppConfig
from assistant.util import get_logger

# ---------------------------------------------------------------------------
# Optional third-party imports (all guarded — the module must import anywhere)
# ---------------------------------------------------------------------------
try:
    import sounddevice as sd
except Exception:
    sd = None

try:
    import vosk
except Exception:
    vosk = None

try:
    import requests
except Exception:
    requests = None

try:
    import speech_recognition as sr
except Exception:
    sr = None

try:
    import numpy as np
except Exception:
    np = None

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SAMPLE_RATE = 16000  # vosk + sounddevice contract (16 kHz mono int16)
BLOCK_SIZE = 1600    # 100 ms of audio per block
SILENCE_RMS = 400.0  # legacy absolute VAD fallback (see _vad_threshold)
WAKE_COOLDOWN = 1.2  # seconds between wake triggers (debounce)
# VAD speech threshold is floor-relative (see _vad_threshold): fixed 400
# RMS dropped quiet-mic speech entirely. Bounds keep it sane both ways.
VAD_MIN_RMS = 100.0
VAD_MAX_RMS = 600.0
VAD_FLOOR_RATIO = 12.0

MODEL_ID = "vosk-model-small-en-us-0.15"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_ID}.zip"
MODEL_DIR = MODELS_DIR / MODEL_ID
MODEL_AM = MODEL_DIR / "am"

# Win32 constants for the ctrl+alt+n fallback hotkey
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 1
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
VK_N = 0x4E

if vosk is not None:
    try:
        vosk.SetLogLevel(-1)  # silence the C++ recognizer chatter
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Shared vosk model cache (module-level, keyed by path)
# ---------------------------------------------------------------------------
_model_lock = threading.Lock()
_model = None  # type: ignore  # noqa — kept as module-level cache
_download_lock = threading.Lock()


def get_vosk_model():
    """Load (once) and return the shared vosk model, or None if unavailable."""
    global _model
    if vosk is None:
        return None
    with _model_lock:
        if _model is not None:
            return _model
        if not MODEL_AM.exists():
            return None
        try:
            _model = vosk.Model(str(MODEL_DIR))
        except Exception:
            _model = None
        return _model


def vosk_model_ready() -> bool:
    """True when the vosk engine is installed and its model file is on disk."""
    return vosk is not None and MODEL_AM.exists()


# ---------------------------------------------------------------------------
# Input-device selection
# ---------------------------------------------------------------------------
# Substrings identifying virtual/loopback capture devices that should be
# skipped during automatic mic selection (DroidCam, Voicemod, Stereo Mix,
# virtual cables, etc.). Physical mics never contain these.
_VIRTUAL_DEVICE_HINTS = (
    "droidcam", "voicemod", "stereo mix", "dubbing", "primary sound capture",
    "wave", "midi", "aux", "what u hear", "loopback", "virtual", "mapper",
)


def list_input_devices() -> list[dict]:
    """All usable input devices: [{"index": int, "name": str}], [] if none."""
    if sd is None:
        return []
    devices: list[dict] = []
    try:
        for i, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0:
                devices.append({"index": i, "name": dev.get("name") or f"Device {i}"})
    except Exception:
        pass
    return devices


def pick_input_device(cfg: "AppConfig", logger=None) -> int | None:
    """Resolve the capture device index to open.

    Priority:
      1. explicit ``cfg.voice.mic_device`` — a device index, or a substring
         matched (case-insensitively) against device names;
      2. auto: the first physical input device, skipping virtual/loopback
         captures (DroidCam, Voicemod, Stereo Mix, ...);
      3. the system default input device.
    Returns None only when no input device exists at all.
    """
    devices = list_input_devices()
    if not devices:
        return None
    want = (cfg.voice.mic_device or "").strip()
    if want:
        if want.isdigit():
            idx = int(want)
            if any(d["index"] == idx for d in devices):
                return idx
        low = want.lower()
        for d in devices:
            if low in d["name"].lower():
                return d["index"]
    for d in devices:
        name = d["name"].lower()
        if any(h in name for h in _VIRTUAL_DEVICE_HINTS):
            continue
        return d["index"]
    try:
        default = sd.default.device
        idx = default[0] if isinstance(default, (tuple, list)) else default
        if isinstance(idx, int) and any(d["index"] == idx for d in devices):
            return idx
    except Exception:
        pass
    return devices[0]["index"]


# ---------------------------------------------------------------------------
# Gain calibration — quiet mics (low Windows input level) must be amplified
# before vosk sees the PCM, or keyword spotting silently fails.
# ---------------------------------------------------------------------------
_gain_cache: dict = {"key": None, "gain": 1.0, "stamp": 0.0, "floor": None}


def _pcm_rms(data) -> float:
    """Root-mean-square amplitude of an int16 PCM block."""
    if data is None or len(data) == 0:
        return 0.0
    if np is not None:
        try:
            arr = np.frombuffer(data, dtype=np.int16).astype(np.float64)
            return float(np.sqrt(np.mean(np.square(arr))))
        except Exception:
            pass
    total = 0.0
    count = 0
    for i in range(0, len(data) - 1, 2):
        s = int.from_bytes(data[i:i + 2], "little", signed=True)
        total += s * s
        count += 1
    return math.sqrt(total / count) if count else 0.0


def _amplify(data, gain: float):
    """Multiply int16 PCM (bytes or numpy array) by gain, clamped."""
    if gain <= 1.001:
        return data
    if np is not None:
        arr = (
            np.frombuffer(data, dtype=np.int16)
            if isinstance(data, (bytes, bytearray, memoryview))
            else np.asarray(data, dtype=np.int16)
        )
        arr = arr.astype(np.float64) * gain
        np.clip(arr, -32768, 32767, out=arr)
        arr = arr.astype(np.int16)
        return arr.tobytes() if isinstance(data, (bytes, bytearray, memoryview)) else arr
    out = bytearray(data)
    for i in range(0, len(out) - 1, 2):
        s = int(int.from_bytes(out[i:i + 2], "little", signed=True) * gain)
        s = 32767 if s > 32767 else (-32768 if s < -32768 else s)
        out[i:i + 2] = s.to_bytes(2, "little", signed=True)
    return bytes(out)


def _measure_noise_floor(device: int | None) -> float | None:
    """Median RMS of ~0.6 s of ambient audio from the device, or None."""
    if sd is None:
        return None
    try:
        with sd.InputStream(
            device=device, samplerate=SAMPLE_RATE, channels=1,
            dtype="int16", blocksize=BLOCK_SIZE,
        ) as s:
            levels = []
            for _ in range(6):
                data, _ = s.read(BLOCK_SIZE)
                levels.append(_pcm_rms(data))
        return sorted(levels)[len(levels) // 2] if levels else None
    except Exception:
        return None


def effective_gain(cfg: "AppConfig", device: int | None, logger=None) -> float:
    """Gain to apply to raw PCM before recognition.

    Quiet mics (low Windows input volume) produce speech at a few dozen RMS
    while vosk expects hundreds/thousands. The noise floor is measured once
    per (device, sensitivity) and cached for 60 s; gain brings estimated
    speech (50x floor) to ~2500 RMS. ``cfg.voice.wake_sensitivity`` (0.5..2.0)
    scales the result. Returns 1.0 (no-op) for healthy loud mics.
    """
    sens = max(0.2, min(5.0, float(getattr(cfg.voice, "wake_sensitivity", 1.0) or 1.0)))
    key = (device, round(sens, 2))
    now = time.monotonic()
    cached = _gain_cache
    if cached["key"] == key and now - cached["stamp"] < 60.0:
        return cached["gain"]
    floor = _measure_noise_floor(device)
    if floor is None or floor <= 0.0:
        gain = 1.0
    else:
        est_speech = floor * 50.0
        gain = 2500.0 / est_speech if est_speech > 0 else 1.0
        # Cap so speech peaks (typically 4-6x RMS) never hard-clip int16;
        # 40x only binds for quiet mics (floor < ~6), loud ones stay ~1x.
        gain = max(1.0, min(40.0, gain))
    gain = gain * sens
    cached.update(key=key, gain=gain, stamp=now, floor=floor)
    if logger is not None:
        logger.info("mic gain calibrated: noise floor=%.1f gain=%.1fx", floor, gain)
    return gain


def _vad_threshold(cfg: "AppConfig", device: int | None, logger=None) -> float:
    """Speech-onset RMS threshold, scaled to the measured noise floor."""
    sens = max(0.2, min(5.0, float(getattr(cfg.voice, "wake_sensitivity", 1.0) or 1.0)))
    key = (device, round(sens, 2))
    now = time.monotonic()
    cached = _gain_cache
    if cached["key"] != key or now - cached["stamp"] >= 60.0:
        effective_gain(cfg, device, logger)  # refresh measurement/cache first
    floor = cached.get("floor")
    if not floor or floor <= 0.0:
        return SILENCE_RMS  # unmeasurable: fall back to the legacy constant
    return max(VAD_MIN_RMS, min(VAD_MAX_RMS, floor * cached["gain"] * VAD_FLOOR_RATIO))


# ---------------------------------------------------------------------------
# AudioListener
# ---------------------------------------------------------------------------
class AudioListener:
    """Continuous background mic thread that detects the wake word.

    Also registers a global hotkey (cfg.voice.hotkey, default ctrl+alt+n) that
    triggers the same wake callback. Only active when started.
    """

    def __init__(self, cfg: AppConfig, on_wake: Callable[[], None] | None = None, logger=None):
        # cfg.voice.wake_word, cfg.voice.wake_enabled, cfg.voice.hotkey,
        # cfg.voice.language
        self.cfg = cfg
        self.log = logger or get_logger("voice.ears")
        self._on_wake = on_wake
        self._wake_word = (cfg.voice.wake_word or DEFAULT_WAKE_WORD).strip().lower()
        self._enabled = bool(cfg.voice.wake_enabled)
        self._language = cfg.voice.language or "en-US"

        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._hotkey_registered = False
        self._model = None
        self._mic_mode = False
        self._recognizer = None
        self._device = None
        self._last_wake = 0.0

    # -- lifecycle ----------------------------------------------------------
    def start(self) -> bool:
        """Start the listener thread.

        Returns False (without raising) if the wake word is disabled, if there
        is no input device, or if the vosk engine is not installed. If the
        vosk model cannot be downloaded, the thread still starts in
        "hotkey-only" mode so the ctrl+alt+n fallback keeps working.
        """
        with self._lock:
            if self.running:
                return True
            if not self._enabled:
                self.log.info("wake word disabled (cfg.voice.wake_enabled=false)")
                return False
            if sd is None:
                self.log.warning("sounddevice not installed; wake listener unavailable")
                return False
            if not self.check_mic():
                self.log.warning("no input device; wake listener unavailable")
                return False
            if vosk is None:
                self.log.warning("vosk not installed; wake listener unavailable")
                return False

            # First run auto-downloads the small en-us model (~40 MB).
            self._model = self._ensure_model()
            self._mic_mode = self._model is not None

            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run, name="nemesis-wake", daemon=True
            )
            self._thread.start()
            self.log.info(
                "wake listener started (mic=%s, hotkey=%s)",
                "yes" if self._mic_mode else "no",
                self.cfg.voice.hotkey,
            )
            return True

    def stop(self) -> None:
        """Stop the thread and unregister the hotkey. Idempotent."""
        self._stop_event.set()
        thread = self._thread
        thread_id = self._thread_id
        if thread is not None and thread.is_alive():
            # Unblock the GetMessageW pump with a WM_QUIT. Retry briefly in
            # case the thread has not created its message queue yet.
            if thread_id is not None:
                user32 = ctypes.windll.user32
                for _ in range(25):
                    if user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0):
                        break
                    time.sleep(0.02)
            thread.join(timeout=2.0)
        self._thread = None
        self._thread_id = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @staticmethod
    def check_mic() -> bool:
        """True if a default input device exists.

        Returns False if sounddevice is missing or reports no input device.
        """
        if sd is None:
            return False
        try:
            sd.query_devices(kind="input")
            return True
        except Exception:
            return False

    # -- internals ----------------------------------------------------------
    def _ensure_model(self):
        """Return the shared vosk model, downloading it on first use."""
        model = get_vosk_model()
        if model is not None:
            return model
        if self._download_model():
            return get_vosk_model()
        self.log.warning(
            "vosk model unavailable — listener will run in hotkey-only mode"
        )
        return None

    def _download_model(self) -> bool:
        """Download and extract the vosk small en-us model into MODELS_DIR.

        The archive is a zip whose top-level folder contains an 'am' file;
        extracting into MODELS_DIR yields exactly that layout. Returns True on
        success, False on any failure (missing requests, no network, corrupt
        archive). Progress is reported to the logger.
        """
        if requests is None:
            self.log.warning("requests not installed; cannot download vosk model")
            return False
        if MODEL_AM.exists():
            return True
        zip_path = MODELS_DIR / f"{MODEL_ID}.zip"
        with _download_lock:
            try:
                MODELS_DIR.mkdir(parents=True, exist_ok=True)
                self.log.info("downloading vosk model %s (~40 MB) ...", MODEL_ID)
                with requests.get(MODEL_URL, stream=True, timeout=30) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    last_pct = -1
                    with open(zip_path, "wb") as out:
                        for chunk in resp.iter_content(chunk_size=1 << 16):
                            if not chunk:
                                continue
                            out.write(chunk)
                            done += len(chunk)
                            if total and (done * 100 // total) - last_pct >= 10:
                                last_pct = done * 100 // total
                                self.log.info("  download %d%%", last_pct)
                self.log.info("extracting vosk model ...")
                with zipfile.ZipFile(zip_path) as zf:
                    zf.extractall(MODELS_DIR)
                zip_path.unlink(missing_ok=True)
                if not MODEL_AM.exists():
                    self.log.error("vosk archive did not contain expected model layout")
                    return False
                self.log.info("vosk model ready at %s", MODEL_DIR)
                return True
            except Exception as exc:
                self.log.warning("vosk model download failed: %s", exc)
                try:
                    zip_path.unlink(missing_ok=True)
                except OSError:
                    pass
                return False

    def _run(self) -> None:
        """Listener thread body: register the hotkey, open the mic stream,
        then pump Win32 messages so WM_HOTKEY wakes us too."""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        # Global hotkey: WM_HOTKEY is posted to this thread's queue, which the
        # GetMessageW pump below drains. The combination is fixed at
        # ctrl+alt+n per the documented fallback activation.
        self._hotkey_registered = bool(
            user32.RegisterHotKey(None, HOTKEY_ID, MOD_ALT | MOD_CONTROL, VK_N)
        )
        if self._hotkey_registered:
            self.log.info("wake hotkey registered: %s", self.cfg.voice.hotkey)
        else:
            self.log.warning(
                "could not register hotkey %r (in use by another app?); "
                "mic wake only",
                self.cfg.voice.hotkey,
            )

        # Mic stream: the callback runs on PortAudio's own thread, so it never
        # blocks the message pump below.
        recognizer = None
        stream = None
        if self._model is not None:
            try:
                # Grammar-based keyword spotting: the recognizer only listens
                # for the wake word and finalizes as soon as it is heard.
                recognizer = vosk.KaldiRecognizer(
                    self._model, SAMPLE_RATE, json.dumps([self._wake_word])
                )
            except Exception as exc:
                self.log.warning("could not create wake recognizer: %s", exc)
            if recognizer is not None:
                try:
                    device = pick_input_device(self.cfg, self.log)
                    # Calibrate gain before the stream opens so the PortAudio
                    # callback below never blocks on measurement.
                    effective_gain(self.cfg, device, self.log)
                    self._device = device
                    stream = sd.InputStream(
                        device=device,
                        samplerate=SAMPLE_RATE,
                        channels=1,
                        dtype="int16",
                        blocksize=BLOCK_SIZE,
                        callback=self._on_audio,
                    )
                    stream.start()
                    dev_name = ""
                    try:
                        dev_name = sd.query_devices(device)["name"] if device is not None else "system default"
                    except Exception:
                        pass
                    self.log.info("mic listening for wake word %r (device: %s)", self._wake_word, dev_name)
                except Exception as exc:
                    self.log.warning("could not open mic stream: %s", exc)
                    recognizer = None
                    stream = None
        self._recognizer = recognizer

        # Win32 message pump (blocking). stop() unblocks it with WM_QUIT.
        msg = ctypes.wintypes.MSG()
        while not self._stop_event.is_set():
            result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result == 0:  # WM_QUIT received
                break
            if result == -1:  # GetMessageW failure
                self.log.warning("GetMessageW failed; exiting listener")
                break
            if msg.message == WM_HOTKEY:
                self._trigger_wake("hotkey")
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        # Cleanup on this thread (streams must be closed from the owning
        # PortAudio context; UnregisterHotKey from the registering thread).
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if self._hotkey_registered:
            user32.UnregisterHotKey(None, HOTKEY_ID)
            self._hotkey_registered = False
        self.log.info("wake listener stopped")

    def _on_audio(self, indata, frames, time_info, status) -> None:
        """sounddevice callback: feed PCM into the recognizer and check for
        the wake word. Runs on PortAudio's thread."""
        recognizer = self._recognizer
        if recognizer is None or self._stop_event.is_set():
            return
        try:
            data = bytes(indata)  # int16 mono, native (little-endian) bytes
            if not data:
                return
            data = _amplify(data, effective_gain(self.cfg, self._device))
            if recognizer.AcceptWaveform(data):
                result = json.loads(recognizer.Result())
            else:
                result = json.loads(recognizer.PartialResult())
            text = (result.get("text") or "").strip().lower()
            if text and self._wake_word in text:
                self._trigger_wake("mic")
        except Exception as exc:
            self.log.debug("wake-word audio error: %s", exc)

    def _trigger_wake(self, source: str) -> None:
        """Fire the wake callback, debounced so a single utterance only
        triggers once. Runs on the listener thread (the app marshals to its
        UI thread itself)."""
        now = time.monotonic()
        if now - self._last_wake < WAKE_COOLDOWN:
            return
        self._last_wake = now
        self.log.info("wake detected (%s)", source)
        callback = self._on_wake
        if callback is not None:
            try:
                callback()
            except Exception as exc:
                self.log.warning("wake callback error: %s", exc)


# ---------------------------------------------------------------------------
# STT
# ---------------------------------------------------------------------------
class STT:
    """Speech-to-text: records from the default mic and returns text.

    Engine selection (cfg.voice.stt_engine):
      'auto'   try Google Web Speech first, fall back to vosk on failure or
               no internet;
      'google' Google Web Speech only;
      'vosk'   local vosk only.
    """

    def __init__(self, cfg: AppConfig, logger=None):
        # cfg.voice.stt_engine (auto|google|vosk), cfg.voice.language
        self.cfg = cfg
        self.log = logger or get_logger("voice.ears")
        self.engine = (cfg.voice.stt_engine or "auto").lower()
        self.language = cfg.voice.language or "en-US"

    def transcribe(self, max_seconds: float = 8.0, silence_timeout: float = 1.4) -> str | None:
        """Record mono 16 kHz 16-bit PCM until silence or max_seconds and
        transcribe it. Returns cleaned lowercase text, or None on
        silence/timeout/error."""
        if sd is None:
            self.log.warning("sounddevice not installed; STT unavailable")
            return None
        if not AudioListener.check_mic():
            self.log.warning("no input device; STT unavailable")
            return None
        if self.engine not in ("auto", "google", "vosk"):
            self.log.warning("unknown stt_engine %r; treating as 'auto'", self.engine)
            self.engine = "auto"
        try:
            pcm = self._record(max_seconds=max_seconds, silence_timeout=silence_timeout)
        except Exception as exc:
            self.log.warning("recording failed: %s", exc)
            return None
        if not pcm:
            return None  # nothing but silence
        return self.transcribe_audio(pcm, SAMPLE_RATE)

    def transcribe_audio(self, pcm_bytes: bytes, sample_rate: int = 16000) -> str | None:
        """Transcribe already-captured PCM (used by tests)."""
        if not pcm_bytes:
            return None
        engine = self.engine
        if engine == "auto":
            text = self._google(pcm_bytes, sample_rate)
            if text:
                return text
            return self._vosk(pcm_bytes, sample_rate)
        if engine == "google":
            return self._google(pcm_bytes, sample_rate)
        if engine == "vosk":
            return self._vosk(pcm_bytes, sample_rate)
        return None

    def vosk_model_ready(self) -> bool:
        return vosk_model_ready()

    # -- recording ----------------------------------------------------------
    def _record(self, max_seconds: float, silence_timeout: float) -> bytes:
        """Record int16 PCM until max_seconds elapses or the audio has been
        silent for silence_timeout. Leading silence is skipped; trailing
        silence is captured so the recognizer gets a clean utterance."""
        max_blocks = max(1, int(max_seconds * SAMPLE_RATE / BLOCK_SIZE))
        max_silent = max(1, int(silence_timeout * SAMPLE_RATE / BLOCK_SIZE))
        chunks: list[bytes] = []
        silent_blocks = 0
        speaking = False
        device = pick_input_device(self.cfg, self.log)
        # Calibrate once per recording; the 60 s cache makes this a no-op
        # when the wake listener measured the same mic recently.
        gain = effective_gain(self.cfg, device, self.log)
        threshold = _vad_threshold(self.cfg, device, self.log)
        with sd.InputStream(
            device=device,
            samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=BLOCK_SIZE
        ) as stream:
            for _ in range(max_blocks):
                data, _overflowed = stream.read(BLOCK_SIZE)
                data = _amplify(data, gain)
                if self._rms(data) >= threshold:
                    speaking = True
                    silent_blocks = 0
                    chunks.append(bytes(data))
                elif speaking:
                    silent_blocks += 1
                    chunks.append(bytes(data))
                    if silent_blocks >= max_silent:
                        break
                # pre-speech silence: skip
        return b"".join(chunks)

    @staticmethod
    def _rms(data) -> float:
        """Root-mean-square amplitude of an int16 sample block."""
        if data is None or data.size == 0:
            return 0.0
        if np is not None:
            try:
                arr = data.astype(np.float64)
                return float(np.sqrt(np.mean(np.square(arr))))
            except Exception:
                pass
        # Fallback (numpy absent): pure-python RMS over a small block.
        total = 0.0
        count = 0
        for sample in memoryview(data).cast("h"):
            total += sample * sample
            count += 1
        return math.sqrt(total / count) if count else 0.0

    # -- engines ------------------------------------------------------------
    def _google(self, pcm_bytes: bytes, sample_rate: int) -> str | None:
        """Google Web Speech (free, no key) via the raw PCM AudioData."""
        if sr is None:
            self.log.debug("speech_recognition not installed; skipping google stt")
            return None
        try:
            audio = sr.AudioData(pcm_bytes, sample_rate=sample_rate, sample_width=2)
            # recognize_google is an instance method in speech_recognition 3.10+
            text = sr.Recognizer().recognize_google(audio, language=self.language)
            return self._clean(text)
        except Exception as exc:
            self.log.info("google stt unavailable: %s", exc)
            return None

    def _vosk(self, pcm_bytes: bytes, sample_rate: int) -> str | None:
        """Local vosk full transcription (no grammar) on the same PCM."""
        model = get_vosk_model()
        if model is None:
            self.log.warning("vosk model unavailable; skipping vosk stt")
            return None
        try:
            recognizer = vosk.KaldiRecognizer(model, sample_rate)
            recognizer.AcceptWaveform(pcm_bytes)
            result = json.loads(recognizer.FinalResult())
            return self._clean(result.get("text", ""))
        except Exception as exc:
            self.log.warning("vosk transcription failed: %s", exc)
            return None

    @staticmethod
    def _clean(text: str) -> str | None:
        """Lowercase + collapse whitespace; None when empty."""
        cleaned = " ".join((text or "").lower().split())
        return cleaned or None
