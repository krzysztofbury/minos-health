"""Everyday ward names over the JGP catalog's "Zakresy świadczeń" columns.

A ward is how hospital staff name where they work ("chirurgia ogólna",
"interna"); the catalog marks each group with the contract scopes that may
settle it. Each ward names the scope columns, by their exact reviewed source
label, and the column markers that place a group in it: in a column such as
"gastroenterologia / gastroenterologia dla dzieci" marker 1 is the first scope,
2 the second and 3 both (catalog legend), so the adult ward takes 1 and 3 and
the children's ward 2 and 3. A column whose second name is only a referral
level ("drugi p. ref.") belongs to one ward with every marker.

The grouper knows a ward by its specialty code (part VIII of the
department code, annex 2 of the identification code regulation), so each ward
also names the code of the hospital ward staff mean by it. A children's ward
takes the odd code one above its adult ward (paragraph 9 section 4).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from minos.domain.reference import ArtifactError

type WardListing = Literal["listed", "not_listed", "unknown"]

_ALL = frozenset((1, 2, 3))
_FIRST = frozenset((1, 3))
_SECOND = frozenset((2, 3))


@dataclass(frozen=True)
class Ward:
    slug: str
    name: str
    specialty: str
    scopes: tuple[tuple[str, frozenset[int]], ...]


def _split(
    slug: str, specialty: str, name: str, shared: str, *own: str
) -> tuple[Ward, Ward]:
    """An adult ward and its children's ward over one two-name column; the
    children's ward drops the adult ward's bracketed catalog name."""
    child = name.split(" (", 1)[0]
    return (
        Ward(
            slug,
            name,
            specialty,
            ((shared, _FIRST), *((label, _ALL) for label in own)),
        ),
        Ward(
            f"{slug}-dla-dzieci",
            f"{child} dla dzieci",
            f"{int(specialty) + 1:04d}",
            ((shared, _SECOND),),
        ),
    )


def _one(slug: str, specialty: str, name: str, *labels: str) -> Ward:
    return Ward(slug, name, specialty, tuple((label, _ALL) for label in labels))


def _with_children(ward: Ward, *labels: str) -> Ward:
    return Ward(
        ward.slug,
        ward.name,
        ward.specialty,
        (*ward.scopes, *((label, _ALL) for label in labels)),
    )


_ALLERGY = _split(
    "alergologia",
    "4010",
    "alergologia",
    "alergologia / alegologia dla dzieci",
    "alergologia specjalistyczna",
)
_AUDIOLOGY = _split(
    "audiologia-i-foniatria",
    "4620",
    "audiologia i foniatria",
    "audiologia i foniatria / audiologia i foniatria dla dzieci",
)
_THORACIC = _split(
    "chirurgia-klatki-piersiowej",
    "4520",
    "chirurgia klatki piersiowej",
    "chirurgia klatki piersiowej/chirurgia klatki piersiowej dla dzieci",
    "chirurgia klatki piersiowej specjalistyczna",
)
_ONCOLOGIC_SURGERY = _split(
    "chirurgia-onkologiczna",
    "4540",
    "chirurgia onkologiczna",
    "chirurgia onkologiczna / chirurgia onkologiczna dla dzieci",
    "chirurgia onkologiczna specjalistyczna",
)
_PLASTIC = _split(
    "chirurgia-plastyczna",
    "4550",
    "chirurgia plastyczna",
    "chirurgia plastyczna / chirurgia plastyczna dla dzieci",
    "chirurgia plastyczna specjalistyczna",
)
_MAXILLOFACIAL = _split(
    "chirurgia-szczekowo-twarzowa",
    "4630",
    "chirurgia szczękowo-twarzowa",
    "chirurgia szczękowo-twarzowa/chirurgia szczękowo-twarzowa dla dzieci",
    "chirurgia szczękowo - twarzowa specjalistyczna",
)
_LUNGS = _split(
    "pulmonologia",
    "4272",
    "pulmonologia (choroby płuc)",
    "choroby płuc / choroby płuc dla dzieci",
    "choroby płuc specjalistyczne",
)
_INFECTIOUS = _split(
    "choroby-zakazne",
    "4340",
    "choroby zakaźne",
    "choroby zakaźne / choroby zakaźne dla dzieci",
)
_DERMATOLOGY = _split(
    "dermatologia-i-wenerologia",
    "4200",
    "dermatologia i wenerologia",
    "dermatologia i wenerologia/dermatologia i wenerologia dla dzieci",
    "dermatologia i wenerologia specjalistyczna",
)
_DIABETOLOGY = _split(
    "diabetologia",
    "4020",
    "diabetologia",
    "diabetologia / diabetologia dla dzieci",
    "diabetologia specjalistyczna",
)
_ENDOCRINOLOGY = _split(
    "endokrynologia",
    "4030",
    "endokrynologia",
    "endokrynologia / endokrynologia dla dzieci",
)
_GASTROENTEROLOGY = _split(
    "gastroenterologia",
    "4050",
    "gastroenterologia",
    "gastroenterologia / gastroenterologia dla dzieci",
    "gastroenterologia specjalistyczna",
)
_IMMUNOLOGY = _split(
    "immunologia-kliniczna",
    "4080",
    "immunologia kliniczna",
    "immunologia kliniczna / immunologia kliniczna dla dzieci",
)
_CARDIAC_SURGERY = _split(
    "kardiochirurgia",
    "4560",
    "kardiochirurgia",
    "kardiochirurgia / kardiochirurgia dla dzieci",
)
_NEPHROLOGY = _split(
    "nefrologia",
    "4130",
    "nefrologia",
    "nefrologia / nefrologia dla dzieci",
    "nefrologia specjalistyczna",
)
_NEUROSURGERY = _split(
    "neurochirurgia",
    "4570",
    "neurochirurgia",
    "neurochirurgia / neurochirurgia dla dzieci",
)
_NEUROLOGY = _split(
    "neurologia",
    "4220",
    "neurologia",
    "neurologia / neurologia dla dzieci",
    "neurologia specjalistyczna",
)
_OPHTHALMOLOGY = _split(
    "okulistyka",
    "4600",
    "okulistyka",
    "okulistyka / okulistyka dla dzieci",
)
_ORTHOPAEDICS = _split(
    "ortopedia-i-traumatologia",
    "4580",
    "ortopedia i traumatologia",
    "ortopedia i traumat narz ruchu/ortopedia i traumat narz ruchu dla dzieci",
)
_LARYNGOLOGY = _split(
    "laryngologia",
    "4610",
    "laryngologia (otorynolaryngologia)",
    "otorynolaryngologia / otorynolaryngologia dla dzieci",
)
_RHEUMATOLOGY = _split(
    "reumatologia",
    "4280",
    "reumatologia",
    "reumatologia / reumatologia dla dzieci",
    "reumatologia specjalistyczna",
)
_TOXICOLOGY = _split(
    "toksykologia-kliniczna",
    "4150",
    "toksykologia kliniczna",
    "toksykologia kliniczna / toksykologia kliniczna dla dzieci",
)
_TRANSPLANTOLOGY = _split(
    "transplantologia-kliniczna",
    "4650",
    "transplantologia kliniczna",
    "transplantologia kliniczna/transplantologia kliniczna dla dzieci",
)
_UROLOGY = _split(
    "urologia",
    "4640",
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
                "4260",
                "anestezjologia i intensywna terapia",
                "anestezjologia i intensywna terapia/AiIT dla dzieci/anestezjologia"
                + " i intensywna terapia - drugi p. ref/AiIT-drugi p. ref. dla dzieci",
            ),
            _one(
                "angiologia",
                "4120",
                "angiologia",
                "angiologia",
                "angiologia specjalistyczna",
            ),
            _AUDIOLOGY[0],
            _with_children(
                _AUDIOLOGY[1], "audiologia i foniatria dla dzieci specjalistyczna"
            ),
            _one(
                "chirurgia-dziecieca",
                "4501",
                "chirurgia dziecięca",
                "chirurgia dziecięca",
            ),
            *_THORACIC,
            _one(
                "chirurgia-naczyniowa",
                "4530",
                "chirurgia naczyniowa",
                "chirurgia naczyniowa / chirurgia naczyniowa- drugi p. ref.",
                "chirurgia naczyniowa specjalistyczna",
                "chirurgia naczyniowa specjalistyczna - drugi poziom ref.",
            ),
            _one("chirurgia-ogolna", "4500", "chirurgia ogólna", "chirurgia ogólna"),
            *_ONCOLOGIC_SURGERY,
            *_PLASTIC,
            *_MAXILLOFACIAL,
            _LUNGS[0],
            _with_children(_LUNGS[1], "choroby płuc dla dzieci specjalistyczne"),
            _one(
                "interna", "4000", "interna (choroby wewnętrzne)", "choroby wewnętrzne"
            ),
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
            _one("geriatria", "4060", "geriatria", "geriatria"),
            _one(
                "ginekologia-onkologiczna",
                "4460",
                "ginekologia onkologiczna",
                "ginekologia onkologiczna",
            ),
            _one("hematologia", "4070", "hematologia", "hematologia"),
            _IMMUNOLOGY[0],
            _with_children(
                _IMMUNOLOGY[1], "immunologia kliniczna dla dzieci specjalistyczna"
            ),
            *_CARDIAC_SURGERY,
            _one(
                "kardiologia",
                "4100",
                "kardiologia",
                "kardiologia",
                "kardiologia specjalistyczna",
            ),
            _one(
                "kardiologia-dla-dzieci",
                "4101",
                "kardiologia dla dzieci",
                "kardiologia dla dzieci",
                "kardiologia dla dzieci specjalistyczna",
            ),
            *_NEPHROLOGY,
            _one(
                "neonatologia",
                "4421",
                "neonatologia",
                "neonatologia/neonatologia-drugi p.ref./neonatologia-trzeci p. ref.",
            ),
            *_NEUROSURGERY,
            _NEUROLOGY[0],
            _with_children(_NEUROLOGY[1], "neurologia dla dzieci specjalistyczna"),
            *_OPHTHALMOLOGY,
            _one(
                "onkologia-i-hematologia-dziecieca",
                "4249",
                "onkologia i hematologia dziecięca",
                "onkologia i hematologia dziecięca",
            ),
            _one(
                "onkologia-kliniczna",
                "4242",
                "onkologia kliniczna",
                "onkologia kliniczna",
                "onkologia kliniczna specjalistyczna",
            ),
            *_ORTHOPAEDICS,
            *_LARYNGOLOGY,
            _one("pediatria", "4401", "pediatria", "pediatria"),
            _one(
                "ginekologia-i-poloznictwo",
                "4450",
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


def wards_of_scope(label: str) -> tuple[str, ...]:
    """The wards that settle under a scope label, whatever the marker."""
    return tuple(
        ward.slug for ward in WARDS if any(scope == label for scope, _ in ward.scopes)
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


def ward_listing(
    departments: Iterable[str], marks: Iterable[tuple[str, int]]
) -> WardListing:
    """Whether a catalog row marks a scope of one of the reported wards.

    One such ward is enough, because the provider settles the whole stay in one
    scope. `not_listed` needs every reported ward and every mark to be in this
    table, so a gap in it never reads as a statement of the catalog.
    """
    reported = set(departments)
    known = [ward for ward in WARDS if ward.specialty in reported]
    marked = tuple(marks)
    for label, marker in marked:
        for ward in known:
            if any(label == scope and marker in own for scope, own in ward.scopes):
                return "listed"
    if (
        not marked
        or {ward.specialty for ward in known} != reported
        or not all(wards_of_scope(label) for label, _ in marked)
    ):
        return "unknown"
    return "not_listed"
