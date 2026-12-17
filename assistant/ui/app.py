"""NEMESIS main window — PySide6 UI (replaces the Tkinter implementation).

Every public control method (append_user, set_state, notify, ...) may be
called from ANY thread — work is queued and drained on the main thread via a
~30 ms QTimer; only the drain loop touches Qt widgets.
"""

from assistant.ui.qt.app import NemesisApp  # noqa: F401
