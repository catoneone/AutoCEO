"""
display.py — Display class alias for ConsoleUI.
Provides the interface described in the task spec (show_round_start, show_role_result, etc.)
while delegating to ConsoleUI.

This module exists for compatibility with the task specification's file list.
All implementation is in console_ui.py.
"""

from __future__ import annotations

from console_ui import ConsoleUI
from models import FounderOutput, Pipeline, RoleResult, RoundResult


class Display(ConsoleUI):
    """
    Task-spec compatible Display class.
    Inherits all methods from ConsoleUI and adds aliases
    for the names specified in the task.
    """

    def show_role_result(self, result: RoleResult) -> None:
        """Show role result (delegates to ConsoleUI)."""
        super().show_role_result(result)

    def show_founder_decision(self, output: FounderOutput, round_number: int = 0) -> None:
        """Show founder decision (delegates to ConsoleUI)."""
        super().show_founder_decision(output, round_number=round_number)

    def show_final_output(self, output: str) -> None:
        """Show final output (delegates to ConsoleUI)."""
        super().show_final_output(output)

    def show_error(self, error: str | Exception) -> None:
        """Show error (delegates to ConsoleUI)."""
        super().show_error(error)
