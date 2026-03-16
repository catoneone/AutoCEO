from ui.console import ConsoleUI
from ui.telegram import TelegramUI

__all__ = ["ConsoleUI", "TelegramUI"]

# TUI import is lazy — requires textual which is optional
def get_tui():
    from ui.tui import AutoCEOApp
    return AutoCEOApp
