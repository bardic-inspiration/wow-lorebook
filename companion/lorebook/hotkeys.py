"""Global hotkeys. Qt only sees keys while one of its windows has focus, and the game has focus, so
system-wide hotkeys use the optional `pynput` package. Without it, use the tray menu instead."""
from __future__ import annotations

from typing import Callable


class Hotkeys:
    def __init__(self, bindings: dict[str, Callable[[], None]]):
        self.bindings = {k: v for k, v in bindings.items() if k}
        self.listener = None
        self.error = ""

    def start(self) -> bool:
        try:
            from pynput import keyboard
        except Exception as exc:  # ImportError, or no display/backend
            self.error = f"global hotkeys off ({exc.__class__.__name__}: install pynput to enable)"
            return False
        try:
            self.listener = keyboard.GlobalHotKeys(self.bindings)
            self.listener.daemon = True
            self.listener.start()
        except Exception as exc:
            self.error = f"global hotkeys failed: {exc}"
            self.listener = None
            return False
        return True

    def stop(self) -> None:
        if self.listener is not None:
            self.listener.stop()
            self.listener = None
