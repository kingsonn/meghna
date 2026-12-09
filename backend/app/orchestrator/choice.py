"""Which of the choices the owner meant: said by name ("Sugar") or by place ("doosra wala").

The question the assistant asks names the choices; the answer picks one. Ordinals are heard in the
three languages the shop speaks, in Devanagari or Latin letters, and a number works too ("2").
"""

import re

ORDINALS: tuple[tuple[str, ...], ...] = (
    ("pehla", "pehli", "pehle", "first", "ek", "पहला", "पहली", "पहले", "एक"),
    ("doosra", "doosri", "doosre", "second", "दूसरा", "दूसरी", "दूसरे"),
    ("teesra", "teesri", "teesre", "third", "तीसरा", "तीसरी", "तीसरे"),
)


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def pick(transcript: str, names: list[str]) -> str | None:
    """The choice the words point at, or None when they point at nothing in the list.

    A name said outright wins over a place in the list; two names said at once pick the first.
    """
    if not names:
        return None
    tokens = set(_tokens(transcript))
    for candidate in names:
        words = _tokens(candidate)
        if words and all(word in tokens for word in words):
            return candidate
    for index, words in enumerate(ORDINALS, start=1):
        if index <= len(names) and (tokens & set(words) or tokens & {str(index)}):
            return names[index - 1]
    return None
