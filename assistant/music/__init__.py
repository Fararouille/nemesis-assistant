"""Local music playback for NEMESIS.

Exposes a single module-level ``controller`` singleton (see
``assistant.music.player``) that drives real audio playback through pygame.
Both the standalone GUI player (``music_player.py``) and the in-process
command extension (``assistant.core.extensions.music_controller``) share this
one controller so they never fight over the audio device.
"""
from __future__ import annotations

from assistant.music.player import controller

__all__ = ["controller"]
