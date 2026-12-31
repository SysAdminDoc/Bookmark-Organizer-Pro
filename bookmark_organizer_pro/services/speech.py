"""Read article text aloud with the voices Windows ships (SAPI 5).

Nothing leaves the computer: SAPI speaks with installed voices. Speech runs on
its own thread with COM initialized there, a chunk of text at a time, and
reports which word it is on so the reader can follow along. It only starts
when the user presses Play, so it can't talk over a screen reader.
"""

from __future__ import annotations

import importlib.util
import locale
import queue
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence, Tuple

from bookmark_organizer_pro.constants import SETTINGS_FILE
from bookmark_organizer_pro.logging_config import log

VOICE_SETTING = "speech_voice"
RATE_SETTING = "speech_rate"
MIN_RATE, MAX_RATE = -10, 10
CHUNK_CHARS = 1500

# SpeechVoiceSpeakFlags: speak without blocking, drop what is queued, and
# read the text as text even when an article holds something like markup.
_SPEAK_ASYNC = 1
_PURGE_BEFORE_SPEAK = 2
_IS_NOT_XML = 16
_POLL_MS = 100


@dataclass(frozen=True)
class Voice:
    name: str
    languages: Tuple[str, ...]


def speech_available() -> bool:
    """Whether Windows voices can be used: Windows with pywin32 installed."""
    if sys.platform != "win32":
        return False
    return all(importlib.util.find_spec(name) is not None for name in ("pythoncom", "win32com"))


def _sapi_voice():
    import win32com.client

    return win32com.client.Dispatch("SAPI.SpVoice")


def _token_languages(attribute: Any) -> Tuple[str, ...]:
    """ISO 639-1 codes for a voice token's ``Language`` attribute ("409;9")."""
    codes: List[str] = []
    for part in str(attribute or "").split(";"):
        try:
            lcid = int(part.strip(), 16)
        except ValueError:
            continue
        name = locale.windows_locale.get(lcid, "")
        code = name.split("_")[0].lower()
        if code and code not in codes:
            codes.append(code)
    return tuple(codes)


def _voices_of(voice) -> List[Tuple[Any, Voice]]:
    found = []
    for token in voice.GetVoices():
        name = str(token.GetAttribute("Name") or "").strip()
        if name:
            found.append((token, Voice(name=name, languages=_token_languages(token.GetAttribute("Language")))))
    return found


def list_voices(voice_factory: Callable[[], Any] = _sapi_voice) -> List[Voice]:
    """The installed voices, or none when SAPI can't be reached."""
    import pythoncom

    pythoncom.CoInitialize()
    try:
        return [info for _token, info in _voices_of(voice_factory())]
    except Exception as exc:  # COM errors carry no common base worth naming
        log.warning("Could not list the Windows voices: %s", exc)
        return []
    finally:
        pythoncom.CoUninitialize()


def pick_voice(voices: Sequence[Voice], language: str, preferred: str = "") -> Optional[Voice]:
    """A voice for ``language``, the chosen one when it speaks it, else the chosen one."""
    language = str(language or "").lower()
    chosen = next((voice for voice in voices if voice.name == preferred), None)
    if language:
        if chosen is not None and language in chosen.languages:
            return chosen
        speaking = next((voice for voice in voices if language in voice.languages), None)
        if speaking is not None:
            return speaking
    return chosen or (voices[0] if voices else None)


def speech_settings(settings_path: str | Path = SETTINGS_FILE) -> Tuple[str, int]:
    """The default voice name ("" for the system's) and the rate, -10 to 10."""
    from bookmark_organizer_pro.services.settings_store import load_settings

    try:
        values = load_settings(settings_path)
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        log.warning("Could not read the read-aloud settings: %s", exc)
        return "", 0
    rate = values.get(RATE_SETTING, 0)
    rate = rate if isinstance(rate, int) and not isinstance(rate, bool) else 0
    return str(values.get(VOICE_SETTING) or ""), max(MIN_RATE, min(MAX_RATE, rate))


def save_speech_settings(voice: str, rate: int, settings_path: str | Path = SETTINGS_FILE) -> None:
    from bookmark_organizer_pro.services.settings_store import update_settings

    update_settings(
        {VOICE_SETTING: str(voice or ""), RATE_SETTING: max(MIN_RATE, min(MAX_RATE, int(rate)))},
        settings_path,
    )


_BREAKS = (re.compile(r"\n\s*\n"), re.compile(r"[.!?]\s"), re.compile(r"\s"))


def speech_chunks(text: str, start: int = 0, size: int = CHUNK_CHARS) -> List[Tuple[int, str]]:
    """``text`` from ``start`` in pieces of at most ``size``, cut at a paragraph,
    a sentence or a space when one is near. Each piece keeps its offset."""
    pieces: List[Tuple[int, str]] = []
    position = max(0, min(len(text), int(start)))
    while position < len(text):
        end = min(len(text), position + size)
        if end < len(text):
            window = text[position:end]
            for pattern in _BREAKS:
                cuts = [match.end() for match in pattern.finditer(window)]
                if cuts and cuts[-1] > size // 3:
                    end = position + cuts[-1]
                    break
        piece = text[position:end]
        if piece.strip():
            pieces.append((position, piece))
        position = end
    return pieces


class ReadAloud:
    """One article being read aloud. ``on_word`` and ``on_finished`` are called
    on the speech thread, so a UI has to hand them over to its own thread."""

    def __init__(
        self,
        text: str,
        *,
        start: int = 0,
        voice_name: str = "",
        rate: int = 0,
        on_word: Optional[Callable[[int, int], None]] = None,
        on_finished: Optional[Callable[[str], None]] = None,
        voice_factory: Callable[[], Any] = _sapi_voice,
        com: bool = True,
    ):
        self._chunks = speech_chunks(text, start)
        self._voice_name = voice_name
        self._rate = max(MIN_RATE, min(MAX_RATE, int(rate)))
        self._on_word = on_word or (lambda _start, _end: None)
        self._on_finished = on_finished or (lambda _reason: None)
        self._voice_factory = voice_factory
        self._com = com
        self._commands: "queue.Queue[str]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self.paused = False  # What the caller asked for; the thread keeps its own.
        self._voice_paused = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="read-aloud", daemon=True)
        self._thread.start()

    def pause(self) -> None:
        self.paused = True
        self._commands.put("pause")

    def resume(self) -> None:
        self.paused = False
        self._commands.put("resume")

    def stop(self) -> None:
        self._commands.put("stop")

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        reason = "error"
        if self._com:
            import pythoncom

            pythoncom.CoInitialize()
        try:
            voice = self._voice_factory()
            for token, info in _voices_of(voice):
                if info.name == self._voice_name:
                    voice.Voice = token
                    break
            voice.Rate = self._rate
            reason = self._speak_all(voice)
        except Exception as exc:  # COM errors carry no common base worth naming
            log.warning("Reading aloud stopped: %s", exc)
        finally:
            if self._com:
                import pythoncom

                pythoncom.CoUninitialize()
            self._on_finished(reason)

    def _speak_all(self, voice) -> str:
        for offset, piece in self._chunks:
            voice.Speak(piece, _SPEAK_ASYNC | _IS_NOT_XML)
            last_word = None
            while True:
                if self._handle_commands(voice):
                    voice.Speak("", _SPEAK_ASYNC | _PURGE_BEFORE_SPEAK)
                    return "stopped"
                if voice.WaitUntilDone(_POLL_MS):
                    break
                if not self._voice_paused:
                    status = voice.Status
                    word = (int(status.InputWordPosition), int(status.InputWordLength))
                    if word != last_word and word[1] > 0:
                        last_word = word
                        self._on_word(offset + word[0], offset + word[0] + word[1])
        return "done"

    def _handle_commands(self, voice) -> bool:
        """Apply queued commands; True means stop. A paused voice waits here."""
        while True:
            try:
                command = self._commands.get(timeout=_POLL_MS / 1000) if self._voice_paused else self._commands.get_nowait()
            except queue.Empty:
                if self._voice_paused:
                    continue
                return False
            if command == "stop":
                if self._voice_paused:
                    voice.Resume()
                    self._voice_paused = False
                return True
            if command == "pause" and not self._voice_paused:
                voice.Pause()
                self._voice_paused = True
            elif command == "resume" and self._voice_paused:
                voice.Resume()
                self._voice_paused = False
            if not self._voice_paused and self._commands.empty():
                return False
