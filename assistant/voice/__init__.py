"""NEMESIS voice module: wake-word listening, speech-to-text and text-to-speech.

Public API:
    AudioListener -- continuous background mic thread that detects the wake
        word and registers a global hotkey (ctrl+alt+n).
    STT          -- speech-to-text: records from the default mic and returns
        cleaned lowercase text (google web speech with vosk fallback).
    TTS          -- text-to-speech (edge-tts neural voices with a pyttsx3
        SAPI5 fallback), asynchronous by default.

Every heavy dependency (sounddevice, vosk, requests, speech_recognition,
pygame, edge-tts, pyttsx3) is optional: missing libraries degrade to
"unavailable" instead of breaking the import.
"""
from .ears import AudioListener, STT
from .speak import TTS

__all__ = ["AudioListener", "STT", "TTS"]
