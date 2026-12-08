"""Incremental text utilities for streaming speech.

* :class:`JsonStringFieldStream` pulls one string field out of a JSON document
  while it is still being generated, so ``say`` can reach TTS before the model
  has finished the rest of its decision.
* :class:`SentenceSplitter` cuts a growing text into speakable sentences.
"""

from __future__ import annotations

import re

_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


class JsonStringFieldStream:
    """Feed JSON text deltas; get back the newly decoded characters of ``field``.

    Only a top-level string field is supported, which is all the grammar allows.
    """

    def __init__(self, field: str):
        self._key = f'"{field}"'
        self._buf = ""
        self._state = "seek"  # seek -> colon -> open -> value -> done
        self._pos = 0
        self._escape = False
        self._unicode: str | None = None
        self.value = ""

    @property
    def done(self) -> bool:
        return self._state == "done"

    def feed(self, delta: str) -> str:
        if self._state == "done" or not delta:
            return ""
        self._buf += delta
        out: list[str] = []
        while self._pos < len(self._buf):
            if self._state == "seek":
                i = self._buf.find(self._key, self._pos)
                if i < 0:
                    # Keep a tail in case the key is split across deltas.
                    self._pos = max(len(self._buf) - len(self._key), 0)
                    break
                self._pos = i + len(self._key)
                self._state = "colon"
            elif self._state in ("colon", "open"):
                ch = self._buf[self._pos]
                self._pos += 1
                if self._state == "colon" and ch == ":":
                    self._state = "open"
                elif self._state == "open" and ch == '"':
                    self._state = "value"
                elif not ch.isspace():
                    # Not the key we want (e.g. the text appeared inside another value).
                    self._state = "seek"
            elif self._state == "value":
                ch = self._buf[self._pos]
                self._pos += 1
                if self._unicode is not None:
                    self._unicode += ch
                    if len(self._unicode) == 4:
                        try:
                            out.append(chr(int(self._unicode, 16)))
                        except ValueError:
                            pass
                        self._unicode = None
                elif self._escape:
                    self._escape = False
                    if ch == "u":
                        self._unicode = ""
                    else:
                        out.append(_ESCAPES.get(ch, ch))
                elif ch == "\\":
                    self._escape = True
                elif ch == '"':
                    self._state = "done"
                    break
                else:
                    out.append(ch)
        text = "".join(out)
        self.value += text
        return text


_ABBREVIATIONS = ("mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.", "vs.", "etc.", "e.g.", "i.e.", "inc.", "ltd.", "no.")
_BOUNDARY = re.compile(r"([.!?]+[\"')\]]*)(\s+)")
_CLAUSE = re.compile(r"([,;:—–])(\s+)")


class SentenceSplitter:
    """Emit complete sentences from streamed text.

    The first chunk is cut early at a clause boundary once ``first_chunk_chars``
    is reached: starting to speak a little sooner matters more than a perfectly
    shaped first sentence. Later sentences are only cut at sentence ends, or at a
    clause boundary once they exceed ``max_chars``.
    """

    def __init__(self, first_chunk_chars: int = 48, max_chars: int = 220):
        self._buf = ""
        self._first = True
        self._first_chunk_chars = first_chunk_chars
        self._max_chars = max_chars

    def feed(self, delta: str) -> list[str]:
        self._buf += delta
        out: list[str] = []
        while True:
            cut = self._find_cut()
            if cut is None:
                break
            sentence, self._buf = self._buf[:cut].strip(), self._buf[cut:]
            if sentence:
                out.append(sentence)
                self._first = False
        return out

    def flush(self) -> list[str]:
        rest, self._buf = self._buf.strip(), ""
        return [rest] if rest else []

    def _find_cut(self) -> int | None:
        for m in _BOUNDARY.finditer(self._buf):
            head = self._buf[: m.end(1)].lower()
            if head.endswith(_ABBREVIATIONS):
                continue
            # "3.5" style decimals never match: the pattern needs whitespace after the dot.
            return m.end()
        limit = self._first_chunk_chars if self._first else self._max_chars
        if len(self._buf) >= limit:
            last = None
            for m in _CLAUSE.finditer(self._buf):
                if m.end(1) >= 24:
                    last = m.end()
                    if self._first:
                        break
            if last is not None:
                return last
            if len(self._buf) >= self._max_chars * 2:
                space = self._buf.rfind(" ", 0, self._max_chars)
                return space + 1 if space > 0 else self._max_chars
        return None


def clean_for_speech(text: str) -> str:
    """Strip characters a TTS engine would read aloud or stumble on."""
    text = re.sub(r"[*_`#>|~]+", "", text)
    text = re.sub(r"\[(\d+)\]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def truncate_spoken(sentences: list[tuple[str, int, int]], played_ms: int) -> str:
    """Return the part of a response the user actually heard.

    ``sentences`` holds ``(text, start_ms, end_ms)`` on the output audio
    timeline. A sentence cut mid-way is truncated by word in proportion to the
    audio that was played.
    """
    heard: list[str] = []
    for text, start, end in sentences:
        if played_ms >= end:
            heard.append(text)
        elif played_ms > start and end > start:
            words = text.split()
            keep = int(len(words) * (played_ms - start) / (end - start))
            if keep > 0:
                heard.append(" ".join(words[:keep]))
            break
        else:
            break
    return " ".join(heard).strip()
