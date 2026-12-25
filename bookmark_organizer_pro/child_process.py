"""Keyword arguments that keep a child process from opening a console window."""

from __future__ import annotations

import os
import subprocess


def quiet_child_options() -> dict:
    """Return ``subprocess`` options for a child started by the windowed app.

    A Windows build with no console of its own gives every console program it
    starts a fresh console window unless the child is told not to make one, and
    such a build has no standard handles for the child to inherit. Callers
    still choose where stdout and stderr go. This supplies the rest.
    """
    options: dict = {"stdin": subprocess.DEVNULL}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    return options
