"""NEMESIS user interface — a dark-futuristic-violet Tkinter shell.

The UI is pure Tkinter + Canvas: every visual (glowing orb, chat bubbles,
chips, toggles, sliders, toasts, settings overlay) is drawn with canvas
primitives, so it runs anywhere without external image assets, PIL, or
customtkinter.

The centerpiece is :class:`assistant.ui.app.NemesisApp`, a thread-safe
main window that other threads drive via ``post(fn)`` and the
``append_*`` / ``set_*`` helpers.

Exports
-------
NemesisApp
    The application window (headless-free, single root). See its
    docstring for the exact public API contract.
"""

from .app import NemesisApp

__all__ = ["NemesisApp"]
