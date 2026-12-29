"""Polish case endings, for words no pinned dictionary can read."""

from itertools import takewhile

_SHORTEST_STEM = 4
_NOUN = ("", "a", "ach", "ami", "e", "em", "i", "ie", "om", "owi", "u", "y", "ą", "ę")
_MASCULINE_PLURAL = "ów"
_ADJECTIVE = (
    *("a", "e", "ego", "ej", "emu", "i", "ich", "ie", "iego", "iej", "iemu"),
    *("im", "imi", "y", "ych", "ym", "ymi", "ą"),
)
_SOFTENED = (
    ("d", "dzi"),
    ("g", "dz"),
    ("k", "c"),
    ("r", "rz"),
    ("t", "ci"),
    ("ł", "l"),
)
_PARADIGMS = (
    frozenset((*_NOUN, _MASCULINE_PLURAL)),
    frozenset(_ADJECTIVE),
    frozenset(("ek", *(f"k{ending}" for ending in _NOUN if ending), "kiem", "ków")),
    frozenset(("ć", "ci", "ciach", "ciami", "ciom", "cią")),
    *(
        frozenset((f"{soft}e", *(f"{hard}{ending}" for ending in _NOUN)))
        for hard, soft in _SOFTENED
    ),
)


def same_declension(typed: str, word: str) -> bool:
    """Both words are one stem with endings of one declension ("wagotomii",
    "wagotomia"), unlike words that only begin alike ("kolono", "koloru")."""
    shared = sum(
        1
        for _ in takewhile(
            lambda pair: pair[0] == pair[1], zip(typed, word, strict=False)
        )
    )
    return any(
        typed[stem:] in endings and word[stem:] in endings
        for stem in range(shared, max(_SHORTEST_STEM, shared - 1) - 1, -1)
        for endings in _PARADIGMS
    )
