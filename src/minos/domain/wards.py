"""Everyday ward names over the JGP catalog's "Zakresy świadczeń" columns.

A ward is how hospital staff name where they work ("chirurgia ogólna",
"interna"); the catalog marks each group with the contract scopes that may
settle it. Each ward names the scope columns, by their exact reviewed source
label, and the column markers that place a group in it: in a column such as
"gastroenterologia / gastroenterologia dla dzieci" marker 1 is the first scope,
2 the second and 3 both (catalog legend), so the adult ward takes 1 and 3 and
the children's ward 2 and 3. A column whose second name is only a referral
level ("drugi p. ref.") belongs to one ward with every marker.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from minos.domain.reference import ArtifactError

_ALL = frozenset((1, 2, 3))
_FIRST = frozenset((1, 3))
_SECOND = frozenset((2, 3))


@dataclass(frozen=True)
class Ward:
    slug: str
    name: str
    scopes: tuple[tuple[str, frozenset[int]], ...]


def _split(slug: str, name: str, shared: str, *own: str) -> tuple[Ward, Ward]:
    """An adult ward and its children's ward over one two-name column; the
    children's ward drops the adult ward's bracketed catalog name."""
    child = name.split(" (", 1)[0]
    return (
        Ward(slug, name, ((shared, _FIRST), *((label, _ALL) for label in own))),
        Ward(f"{slug}-dla-dzieci", f"{child} dla dzieci", ((shared, _SECOND),)),
    )


def _one(slug: str, name: str, *labels: str) -> Ward:
    return Ward(slug, name, tuple((label, _ALL) for label in labels))


def _with_children(ward: Ward, *labels: str) -> Ward:
    return Ward(
        ward.slug, ward.name, (*ward.scopes, *((label, _ALL) for label in labels))
    )


_ALLERGY = _split(
    "alergologia",
    "alergologia",
    "alergologia / alegologia dla dzieci",
    "alergologia specjalistyczna",
)
_AUDIOLOGY = _split(
    "audiologia-i-foniatria",
    "audiologia i foniatria",
    "audiologia i foniatria / audiologia i foniatria dla dzieci",
)
_THORACIC = _split(
    "chirurgia-klatki-piersiowej",
    "chirurgia klatki piersiowej",
    "chirurgia klatki piersiowej/chirurgia klatki piersiowej dla dzieci",
    "chirurgia klatki piersiowej specjalistyczna",
)
_ONCOLOGIC_SURGERY = _split(
    "chirurgia-onkologiczna",
    "chirurgia onkologiczna",
    "chirurgia onkologiczna / chirurgia onkologiczna dla dzieci",
    "chirurgia onkologiczna specjalistyczna",
)
_PLASTIC = _split(
    "chirurgia-plastyczna",
    "chirurgia plastyczna",
    "chirurgia plastyczna / chirurgia plastyczna dla dzieci",
    "chirurgia plastyczna specjalistyczna",
)
_MAXILLOFACIAL = _split(
    "chirurgia-szczekowo-twarzowa",
    "chirurgia szczękowo-twarzowa",
    "chirurgia szczękowo-twarzowa/chirurgia szczękowo-twarzowa dla dzieci",
    "chirurgia szczękowo - twarzowa specjalistyczna",
)
_LUNGS = _split(
    "pulmonologia",
    "pulmonologia (choroby płuc)",
    "choroby płuc / choroby płuc dla dzieci",
    "choroby płuc specjalistyczne",
)
_INFECTIOUS = _split(
    "choroby-zakazne",
    "choroby zakaźne",
    "choroby zakaźne / choroby zakaźne dla dzieci",
)
_DERMATOLOGY = _split(
    "dermatologia-i-wenerologia",
    "dermatologia i wenerologia",
    "dermatologia i wenerologia/dermatologia i wenerologia dla dzieci",
    "dermatologia i wenerologia specjalistyczna",
)
_DIABETOLOGY = _split(
    "diabetologia",
    "diabetologia",
    "diabetologia / diabetologia dla dzieci",
    "diabetologia specjalistyczna",
)
_ENDOCRINOLOGY = _split(
    "endokrynologia",
    "endokrynologia",
    "endokrynologia / endokrynologia dla dzieci",
)
_GASTROENTEROLOGY = _split(
    "gastroenterologia",
    "gastroenterologia",
    "gastroenterologia / gastroenterologia dla dzieci",
    "gastroenterologia specjalistyczna",
)
_IMMUNOLOGY = _split(
    "immunologia-kliniczna",
    "immunologia kliniczna",
    "immunologia kliniczna / immunologia kliniczna dla dzieci",
)
_CARDIAC_SURGERY = _split(
    "kardiochirurgia",
    "kardiochirurgia",
    "kardiochirurgia / kardiochirurgia dla dzieci",
)
_NEPHROLOGY = _split(
    "nefrologia",
    "nefrologia",
    "nefrologia / nefrologia dla dzieci",
    "nefrologia specjalistyczna",
)
_NEUROSURGERY = _split(
    "neurochirurgia",
    "neurochirurgia",
    "neurochirurgia / neurochirurgia dla dzieci",
)
_NEUROLOGY = _split(
    "neurologia",
    "neurologia",
    "neurologia / neurologia dla dzieci",
    "neurologia specjalistyczna",
)
_OPHTHALMOLOGY = _split(
    "okulistyka",
    "okulistyka",
    "okulistyka / okulistyka dla dzieci",
)
_ORTHOPAEDICS = _split(
    "ortopedia-i-traumatologia",
    "ortopedia i traumatologia",
    "ortopedia i traumat narz ruchu/ortopedia i traumat narz ruchu dla dzieci",
)
_LARYNGOLOGY = _split(
    "laryngologia",
    "laryngologia (otorynolaryngologia)",
    "otorynolaryngologia / otorynolaryngologia dla dzieci",
)
_RHEUMATOLOGY = _split(
    "reumatologia",
    "reumatologia",
    "reumatologia / reumatologia dla dzieci",
    "reumatologia specjalistyczna",
)
_TOXICOLOGY = _split(
    "toksykologia-kliniczna",
    "toksykologia kliniczna",
    "toksykologia kliniczna / toksykologia kliniczna dla dzieci",
)
_TRANSPLANTOLOGY = _split(
    "transplantologia-kliniczna",
    "transplantologia kliniczna",
    "transplantologia kliniczna/transplantologia kliniczna dla dzieci",
)
_UROLOGY = _split(
    "urologia",
    "urologia",
    "urologia / urologia dla dzieci",
    "urologia spcjalistyczna",
)

# Why: in everyday-name order, so the list reads as the picker shows it.
WARDS: tuple[Ward, ...] = tuple(
    sorted(
        (
            _ALLERGY[0],
            _with_children(_ALLERGY[1], "alergologia specjalistyczna dla dzieci"),
            _one(
                "anestezjologia-i-intensywna-terapia",
                "anestezjologia i intensywna terapia",
                "anestezjologia i intensywna terapia/AiIT dla dzieci/anestezjologia"
                + " i intensywna terapia - drugi p. ref/AiIT-drugi p. ref. dla dzieci",
            ),
            _one(
                "angiologia", "angiologia", "angiologia", "angiologia specjalistyczna"
            ),
            _AUDIOLOGY[0],
            _with_children(
                _AUDIOLOGY[1], "audiologia i foniatria dla dzieci specjalistyczna"
            ),
            _one("chirurgia-dziecieca", "chirurgia dziecięca", "chirurgia dziecięca"),
            *_THORACIC,
            _one(
                "chirurgia-naczyniowa",
                "chirurgia naczyniowa",
                "chirurgia naczyniowa / chirurgia naczyniowa- drugi p. ref.",
                "chirurgia naczyniowa specjalistyczna",
                "chirurgia naczyniowa specjalistyczna - drugi poziom ref.",
            ),
            _one("chirurgia-ogolna", "chirurgia ogólna", "chirurgia ogólna"),
            *_ONCOLOGIC_SURGERY,
            *_PLASTIC,
            *_MAXILLOFACIAL,
            _LUNGS[0],
            _with_children(_LUNGS[1], "choroby płuc dla dzieci specjalistyczne"),
            _one("interna", "interna (choroby wewnętrzne)", "choroby wewnętrzne"),
            *_INFECTIOUS,
            _DERMATOLOGY[0],
            _with_children(
                _DERMATOLOGY[1], "dermatologia i wenerologia dla dzieci specjalistyczna"
            ),
            _DIABETOLOGY[0],
            _with_children(_DIABETOLOGY[1], "diabetologia dla dzieci specjalistyczna"),
            _ENDOCRINOLOGY[0],
            _with_children(
                _ENDOCRINOLOGY[1], "endokrynologia dla dzieci specjalistyczna"
            ),
            *_GASTROENTEROLOGY,
            _one("geriatria", "geriatria", "geriatria"),
            _one(
                "ginekologia-onkologiczna",
                "ginekologia onkologiczna",
                "ginekologia onkologiczna",
            ),
            _one("hematologia", "hematologia", "hematologia"),
            _IMMUNOLOGY[0],
            _with_children(
                _IMMUNOLOGY[1], "immunologia kliniczna dla dzieci specjalistyczna"
            ),
            *_CARDIAC_SURGERY,
            _one(
                "kardiologia",
                "kardiologia",
                "kardiologia",
                "kardiologia specjalistyczna",
            ),
            _one(
                "kardiologia-dla-dzieci",
                "kardiologia dla dzieci",
                "kardiologia dla dzieci",
                "kardiologia dla dzieci specjalistyczna",
            ),
            *_NEPHROLOGY,
            _one(
                "neonatologia",
                "neonatologia",
                "neonatologia/neonatologia-drugi p.ref./neonatologia-trzeci p. ref.",
            ),
            *_NEUROSURGERY,
            _NEUROLOGY[0],
            _with_children(_NEUROLOGY[1], "neurologia dla dzieci specjalistyczna"),
            *_OPHTHALMOLOGY,
            _one(
                "onkologia-i-hematologia-dziecieca",
                "onkologia i hematologia dziecięca",
                "onkologia i hematologia dziecięca",
            ),
            _one(
                "onkologia-kliniczna",
                "onkologia kliniczna",
                "onkologia kliniczna",
                "onkologia kliniczna specjalistyczna",
            ),
            *_ORTHOPAEDICS,
            *_LARYNGOLOGY,
            _one("pediatria", "pediatria", "pediatria"),
            _one(
                "ginekologia-i-poloznictwo",
                "ginekologia i położnictwo",
                "położnictwo i ginekologia/poł. i gin.-drugi p.ref./poł. i gin.-trzeci p.ref.",
            ),
            _RHEUMATOLOGY[0],
            _with_children(_RHEUMATOLOGY[1], "reumatologia dla dzieci specjalistyczna"),
            *_TOXICOLOGY,
            *_TRANSPLANTOLOGY,
            *_UROLOGY,
        ),
        key=lambda ward: ward.name,
    )
)


def wards_of(marks: Iterable[tuple[str, int]]) -> tuple[str, ...]:
    """The wards a catalog row's scope marks place it in, in WARDS order.

    A label no ward names is a source change the table has not reviewed; it
    fails rather than leave the group out of every ward.
    """
    placed: set[str] = set()
    for label, marker in marks:
        found = False
        for ward in WARDS:
            for scope, markers in ward.scopes:
                if scope == label:
                    found = True
                    if marker in markers:
                        placed.add(ward.slug)
        if not found:
            raise ArtifactError("catalog scope label has no ward")
    return tuple(ward.slug for ward in WARDS if ward.slug in placed)
