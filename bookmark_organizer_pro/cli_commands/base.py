"""Error reporting that BookmarkCLI and every command mixin share."""

from __future__ import annotations

import sys


class CommandBase:
    """The stderr and exit-code helpers each command handler reports through."""

    @staticmethod
    def _error(message: str) -> None:
        """Print a user-facing error to stderr so pipes/scripts can see it.

        Many handlers previously logged errors via ``log.error`` (which may not
        reach the terminal) and the process still exited 0, so callers couldn't
        detect failures. Errors now go to stderr and handlers return non-zero.
        """
        print(message, file=sys.stderr)

    @classmethod
    def _failure(cls, message: str) -> int:
        """Report an operational or not-found failure."""
        cls._error(message)
        return 1

    @classmethod
    def _usage_error(cls, message: str) -> int:
        """Report invalid command usage."""
        cls._error(message)
        return 2
