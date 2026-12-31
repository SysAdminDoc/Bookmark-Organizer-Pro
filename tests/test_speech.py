"""Read aloud: chunking, word following, pause and stop, voice choice. No sound."""

from __future__ import annotations

import re
import threading
from types import SimpleNamespace

from bookmark_organizer_pro.services import speech


class _Token:
    def __init__(self, name, language):
        self.attributes = {"Name": name, "Language": language}

    def GetAttribute(self, key):
        return self.attributes[key]


class _FakeVoice:
    """Speaks a word per wait, the way SAPI reports InputWordPosition."""

    def __init__(self, stop_after_words=None):
        self.tokens = [_Token("Anna", "407"), _Token("Zira", "409")]
        self.Voice = None
        self.Rate = 0
        self.spoken, self.calls = [], []
        self.words, self.index = [], 0
        self.stop_after_words = stop_after_words
        self.heard = 0
        self.unpaused = threading.Event()
        self.unpaused.set()

    def GetVoices(self):
        return self.tokens

    def Speak(self, text, flags):
        if text:
            self.spoken.append(text)
            self.words = [(m.start(), m.end() - m.start()) for m in re.finditer(r"\S+", text)]
            self.index = 0
        else:
            self.calls.append(("purge", flags))

    def WaitUntilDone(self, _ms):
        self.unpaused.wait(1)
        if self.index >= len(self.words):
            return True
        self.index += 1
        self.heard += 1
        return False

    @property
    def Status(self):
        position, length = self.words[self.index - 1]
        return SimpleNamespace(InputWordPosition=position, InputWordLength=length)

    def Pause(self):
        self.calls.append("pause")

    def Resume(self):
        self.calls.append("resume")


def test_reading_follows_each_word_from_the_start_position_and_stops_on_request():
    text = "Skip this.\n\nFirst paragraph here.\n\nSecond one follows."
    start = text.index("First")
    voice = _FakeVoice()
    words, finished = [], []
    reader = speech.ReadAloud(
        text, start=start, voice_name="Zira", rate=3,
        on_word=lambda a, b: words.append(text[a:b]), on_finished=finished.append,
        voice_factory=lambda: voice, com=False,
    )
    reader.start()
    reader.join(5)

    assert finished == ["done"]
    assert voice.Voice is voice.tokens[1] and voice.Rate == 3
    assert "".join(voice.spoken) == text[start:]
    assert words == ["First", "paragraph", "here.", "Second", "one", "follows."]

    voice = _FakeVoice()
    voice.unpaused.clear()
    finished = []
    reader = speech.ReadAloud("one two three four", on_finished=finished.append,
                              voice_factory=lambda: voice, com=False)
    reader.start()
    reader.pause()
    reader.stop()
    voice.unpaused.set()
    reader.join(5)
    assert finished == ["stopped"]
    assert voice.calls[:2] == ["pause", "resume"]
    assert voice.calls[2] == ("purge", 1 | 2)
    assert voice.heard < 4


def test_long_text_is_cut_at_paragraphs_and_a_voice_is_picked_for_the_language():
    text = ("word " * 200 + "\n\n") * 3
    pieces = speech.speech_chunks(text, 0, size=1500)
    assert "".join(piece for _offset, piece in pieces) == text
    assert all(text[offset:offset + len(piece)] == piece for offset, piece in pieces)
    assert all(piece.endswith("\n\n") for _offset, piece in pieces)

    voices = [speech.Voice("Zira", ("en",)), speech.Voice("Anna", ("de",))]
    assert speech.pick_voice(voices, "de", preferred="Zira").name == "Anna"
    assert speech.pick_voice(voices, "en", preferred="Zira").name == "Zira"
    assert speech.pick_voice(voices, "ja", preferred="Anna").name == "Anna"
    assert speech._token_languages("409;9") == ("en",)
