import json
import shutil
import sys
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.http.app import create_app
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import SourceManifest
from minos.store.bundle_cache import BundleCache
from minos.store.known_words import known_words
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from scripts import check_suggestion_order
from scripts.check_suggestion_order import (
    Answer,
    Shown,
    check,
    check_genitives,
    genitives,
    misplaced,
    ranked,
    suggest_all,
)
from tests.fixtures import icd11
from tests.fixtures.icd9_xml import XML
from tests.fixtures.icd9_xml import source_manifest as icd9_manifest
from tests.integration.test_name_search import DAY
from tests.integration.test_search_jgp import ranked_bundle

__all__ = ["ranked_bundle"]
needs_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="Node ranks suggestions as the page does"
)


def _with_names(ranked_bundle: Path, tmp_path: Path, first: str, second: str) -> Path:
    """The bundle with other names for the ICD-9 codes A and AA."""
    content = XML.replace(b"Synthetic chapter", first.encode()).replace(
        b"Synthetic parent", second.encode()
    )
    icd9 = icd9_manifest(content)
    _ = (tmp_path / "blobs/sha256" / icd9.sha256).write_bytes(content)
    dataset = read_artifact_manifest(ranked_bundle).dataset
    sources = tuple(
        icd9 if source.release_id == icd9.release_id else source
        for source in dataset.sources
    )
    bundle = tmp_path / "similar"
    _ = build_reference_artifact(
        dataset.model_copy(update={"sources": sources}), tmp_path, bundle
    )
    return bundle


@pytest.fixture
def similar_bundle(ranked_bundle: Path, tmp_path: Path) -> Path:
    """ICD-10 holds only "kategoria"; ICD-9 has it as a short name beside a long
    one with "kategorizacja", so the similar word scores higher there."""
    return _with_names(
        ranked_bundle,
        tmp_path,
        "Kategoria",
        "Synthetic kategorizacja in a longer name",
    )


def _listed(items: tuple[Shown, ...]) -> list[tuple[str, str]]:
    return [(item.code, item.match_type) for item in items]


@needs_node
def test_a_name_that_begins_as_typed_leads_a_similar_word_of_an_earlier_source(
    similar_bundle: Path,
) -> None:
    (unfinished, bare) = suggest_all(similar_bundle, DAY, ("kategoriz", "KATEGORIZ"))
    assert _listed(unfinished.suggestions) == [
        ("AA", "prefix_tokens"),
        ("M00", "partial_tokens"),
        ("A", "partial_tokens"),
    ]
    assert bare.suggestions == unfinished.suggestions


@needs_node
def test_a_procedure_that_begins_as_typed_is_listed_above_a_similar_word(
    similar_bundle: Path,
) -> None:
    (one, several) = suggest_all(
        similar_bundle, DAY, ("kategoriz", "kategoriz numeric")
    )
    assert _listed(one.procedures) == [
        ("AA", "morphology_tokens"),
        ("A", "partial_tokens"),
    ]
    assert [item.code for item in several.procedures] == ["A", "00.00001", "AA"]


@needs_node
def test_a_beginning_typed_without_polish_letters_is_no_similar_word(
    ranked_bundle: Path, tmp_path: Path
) -> None:
    bundle = _with_names(
        ranked_bundle,
        tmp_path,
        "Synthetic obejmująca in a longer name",
        "Obejmujnik",
    )
    (bare, spelled) = suggest_all(bundle, DAY, ("obejmuja", "obejmują"))
    assert _listed(bare.procedures) == [
        ("A", "folded_tokens"),
        ("AA", "partial_tokens"),
    ]
    assert _listed(spelled.procedures) == [
        ("A", "morphology_tokens"),
        ("AA", "partial_tokens"),
    ]


@needs_node
def test_a_similar_word_stays_last_when_the_typed_word_splits_into_pieces(
    ranked_bundle: Path, tmp_path: Path
) -> None:
    bundle = _with_names(
        ranked_bundle, tmp_path, "Mielogram", "Synthetic mielografia in a longer name"
    )
    (found,) = suggest_all(bundle, DAY, ("mielografi",))
    assert _listed(found.procedures) == [
        ("AA", "partial_tokens"),
        ("A", "partial_tokens"),
    ]


@needs_node
def test_an_inflected_word_still_finds_its_code(similar_bundle: Path) -> None:
    (found,) = suggest_all(similar_bundle, DAY, ("kategoriach",))
    assert _listed(found.suggestions) == [
        ("M00", "morphology_tokens"),
        ("A", "morphology_tokens"),
    ]


@pytest.fixture
def inflected_bundle(ranked_bundle: Path, tmp_path: Path) -> Path:
    """ICD-10 holds only "kategoria"; each ICD-9 name is spelled by the other in
    the genitive, which the Polish dictionary cannot read."""
    return _with_names(
        ranked_bundle,
        tmp_path,
        "Kategoriomia po skopotomii",
        "Skopotomia kategoria po kategoriomii",
    )


@needs_node
def test_an_inflected_word_no_dictionary_knows_leads_a_similar_word(
    inflected_bundle: Path,
) -> None:
    (alone, phrase, unfinished) = suggest_all(
        inflected_bundle, DAY, ("kategoriomii", "skopotomii kategorii", "kategoriomi")
    )
    assert _listed(alone.suggestions) == [
        ("AA", "prefix_tokens"),
        ("A", "prefix_tokens"),
        ("M00", "partial_tokens"),
    ]
    assert _listed(phrase.suggestions)[:2] == [
        ("AA", "prefix_tokens"),
        ("M00", "partial_tokens"),
    ]
    assert (alone.unfinished, unfinished.unfinished) == (False, True)


def _with_icd11(bundle: Path, tmp_path: Path, second_title: str) -> Path:
    """The bundle plus an ICD-11 release whose code 1A01 has the given title."""
    content = (
        icd11.export()
        .decode()
        .replace("Druga syntetyczna choroba", second_title)
        .encode()
    )
    digest, size = icd11.stage(tmp_path, content)
    added = SourceManifest.model_validate_json(
        json.dumps(
            {
                **icd11.source(tmp_path),
                "release_id": f"icd11-rsk-{icd11.RELEASE}-{digest[:12]}",
                "sha256": digest,
                "size_bytes": size,
            }
        )
    )
    dataset = read_artifact_manifest(bundle).dataset
    output = tmp_path / "with-icd11"
    _ = build_reference_artifact(
        dataset.model_copy(update={"sources": (*dataset.sources, added)}),
        tmp_path,
        output,
    )
    return output


@needs_node
def test_a_word_only_icd11_completes_keeps_the_place_of_its_other_case(
    ranked_bundle: Path, tmp_path: Path
) -> None:
    """ICD-10 holds only "kategoria"; no name holds the typed word itself."""
    bundle = _with_icd11(
        _with_names(ranked_bundle, tmp_path, "Kategoriomia", "Synthetic parent"),
        tmp_path,
        "Kategoriomiiowa choroba",
    )
    with open_reference_bundle(bundle) as (connection, _):
        known = known_words(connection, BundleCache())
    assert known.begins("kategoriomii")
    for completed_by_icd9_icd10_or_jgp in ("kategoriomi", "etykiet", "artroskopow"):
        assert known.unfinished(completed_by_icd9_icd10_or_jgp)
    (found,) = suggest_all(bundle, DAY, ("kategoriomii",))
    assert _listed(found.suggestions) == [
        ("A", "prefix_tokens"),
        ("M00", "partial_tokens"),
    ]


def _suggested_with_icd11_ticked(bundle: Path, typed: str) -> list[Shown]:
    """What the home page lists with all four sources ticked, in its box order."""
    with TestClient(create_app(bundle)) as client:
        offered = cast(
            list[dict[str, str]], client.get("/api/v1/releases").json()["releases"]
        )
        releases: dict[str, str] = {}
        for release in offered:
            _ = releases.setdefault(release["system"], release["release_id"])
        lists: list[list[dict[str, object]]] = []
        for system in ("icd10-pl", "icd9-pl", "jgp", "icd11-pl"):
            asked: dict[str, object] = {"system": system, "query": typed, "limit": 4}
            if system != "jgp":
                asked["release_id"] = releases[system]
            answer = client.post("/api/v1/search", json=asked)
            assert answer.status_code == 200
            results = cast(list[dict[str, object]], answer.json()["results"])
            lists.append([hit for hit in results if hit.get("code")])
    (order,) = ranked([lists])
    return [
        Shown(
            cast(str, hit["code"]),
            cast(str, hit["match_type"]),
            cast(str, hit["label"]),
            cast(dict[str, str], hit.get("match") or {}).get("text", ""),
        )
        for hit in order
    ]


@needs_node
def test_with_icd11_ticked_a_look_alike_stands_above_a_name_that_begins_as_typed(
    ranked_bundle: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The accepted cost (#529): only ICD-11 holds a word that begins "antye", and
    ICD-9's "anty" differs from it by a noun ending, so it counts as inflected."""
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    bundle = _with_icd11(
        _with_names(
            ranked_bundle, tmp_path, "Przeciwciała anty-Yersinia", "Synthetic parent"
        ),
        tmp_path,
        "Antyestrogen",
    )
    shown = _suggested_with_icd11_ticked(bundle, "antye")
    assert _listed(tuple(shown)) == [
        ("A", "prefix_tokens"),
        ("1A01", "prefix_tokens"),
    ]
    assert [item.begins("antye") for item in shown] == [False, True]


@pytest.fixture
def polish_letters_bundle(ranked_bundle: Path, tmp_path: Path) -> Path:
    """ICD-10 holds only "kategoria"; the ICD-9 names have Polish letters at the end."""
    return _with_names(
        ranked_bundle,
        tmp_path,
        "Skopotomia kategoriąca",
        "Synthetic kategorość po skopotomii",
    )


@needs_node
def test_an_inflected_word_typed_without_polish_letters_leads_a_similar_word(
    polish_letters_bundle: Path,
) -> None:
    (noun, adjective, phrase) = suggest_all(
        polish_letters_bundle,
        DAY,
        ("kategorosci", "kategoriacej", "skopotomii kategoriacej"),
    )
    for found, code in ((noun, "AA"), (adjective, "A"), (phrase, "A")):
        assert _listed(found.suggestions)[:2] == [
            (code, "folded_tokens"),
            ("M00", "partial_tokens"),
        ]


@needs_node
def test_a_genitive_counts_when_it_leads_to_the_name_it_asks_for(
    inflected_bundle: Path,
) -> None:
    nothing = {"typed": 0, "first_holds_every_word": 0, "one_of_three_does": 0}
    assert check_genitives(inflected_bundle, DAY) == {
        "as_spelled": {
            "typed": 2,
            "first_holds_every_word": 1,
            "one_of_three_does": 2,
            "first_does_not": ["skopotomii kategoriej"],
        },
        "without_polish_letters": {**nothing, "first_does_not": []},
    }


@needs_node
def test_a_genitive_is_also_counted_without_its_polish_letters(
    polish_letters_bundle: Path,
) -> None:
    counted = check_genitives(polish_letters_bundle, DAY)
    assert counted["without_polish_letters"] == {
        "typed": 1,
        "first_holds_every_word": 1,
        "one_of_three_does": 1,
        "first_does_not": [],
    }


def test_a_genitive_is_built_from_an_operation_and_the_word_after_it() -> None:
    names = ("Wagotomia selektywna", "Skopia", "Skopia oka", "Badanie moczu", "")
    assert genitives(names) == {
        "wagotomii": ("wagotomi",),
        "wagotomii selektywnej": ("wagotomi", "selektywn"),
        "skopii": ("skopi",),
    }


@needs_node
def test_no_beginning_of_a_word_suggests_a_similar_word_first(
    similar_bundle: Path,
) -> None:
    report = check(similar_bundle, DAY)
    assert report["misplaced"] == {"suggestions": 0, "procedures": 0}


BEGINS = Shown("45.23", "prefix_tokens", "Kolonoskopia", "")
SIMILAR = Shown("L67", "partial_tokens", "Zaburzenia koloru", "")


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ((SIMILAR, BEGINS), SIMILAR),
        ((BEGINS, SIMILAR), None),
        ((SIMILAR,), None),
        ((BEGINS, SIMILAR, BEGINS), SIMILAR),
        ((Shown("L67", "prefix_tokens", "Zaburzenia koloru", ""), BEGINS), "L67"),
        ((Shown("K34", "morphology_tokens", "Okrężnica", ""), BEGINS), None),
        ((Shown("Z01", "partial_tokens", "Badanie", "kolonoskopia"), BEGINS), None),
        ((Shown("Z01", "partial_tokens", "Fiberokolonoskopia", ""), BEGINS), None),
        ((Shown("Z01", "partial_tokens", "Inne", "", "Kolonoskopia"), BEGINS), None),
        ((SIMILAR, Shown("Z01", "partial_tokens", "Inne", "", "Kolonoskopia")), None),
        ((), None),
    ],
)
def test_only_a_weak_hit_above_a_name_that_begins_as_typed_is_misplaced(
    items: tuple[Shown, ...], expected: Shown | str | None
) -> None:
    found = misplaced("kolono", items)
    assert (found.code if isinstance(expected, str) and found else found) == expected


def test_a_name_holding_the_word_typed_without_polish_letters_is_not_misplaced() -> (
    None
):
    inner = Shown("A", "partial_tokens", "Zabieg przedżołądkowy", "")
    begins = Shown("B", "folded_tokens", "Żołądkowy", "")
    assert misplaced("zoladk", (inner, begins)) is None
    assert misplaced("zoladk", (SIMILAR, begins)) == SIMILAR


def test_another_case_of_a_finished_word_is_not_misplaced() -> None:
    other = Shown("44.0", "prefix_tokens", "Wagotomia", "")
    begins = Shown("K91.1", "prefix_tokens", "Zespoły", "Stan po wagotomii")
    assert misplaced("wagotomii", (other, begins), unfinished=False) is None
    assert misplaced("wagotomii", (other, begins), unfinished=True) == other
    assert misplaced("wagotomii", (SIMILAR, begins), unfinished=False) == SIMILAR
    bare = Shown("I74", "prefix_tokens", "Zatorowość", "")
    typed_so = Shown("G06.0", "prefix_tokens", "Ropień", "Stan po zatorowosci")
    assert misplaced("zatorowosci", (bare, typed_so), unfinished=False) is None
    child = Shown("44.01", "prefix_tokens", "Pnia", "Pnia", "Wagotomia")
    assert misplaced("wagotomii", (child, begins), unfinished=False) is None


@pytest.mark.parametrize("name", ["suggestions", "procedures", None])
def test_the_check_counts_and_fails_on_a_misplaced_hit(
    ranked_bundle: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str | None,
) -> None:
    def answers(*_arguments: object) -> list[Answer]:
        wrong, right = (SIMILAR, BEGINS), (BEGINS, SIMILAR)
        return [
            Answer(
                "kolono",
                wrong if name == "suggestions" else right,
                wrong if name == "procedures" else right,
            ),
            Answer("kolor", (), ()),
            Answer("kolorektal", (SIMILAR,), ()),
        ]

    def no_names(*_arguments: object) -> dict[str, object]:
        return {}

    monkeypatch.setattr(check_suggestion_order, "suggest_all", answers)
    monkeypatch.setattr(check_suggestion_order, "check_genitives", no_names)
    monkeypatch.setattr(sys, "argv", ["check", str(ranked_bundle), "--workers", "1"])
    with pytest.raises(SystemExit) as ended:
        check_suggestion_order.main()
    report = cast(dict[str, object], json.loads(capsys.readouterr().out))
    assert ended.value.code == (0 if name is None else 1)
    assert report["misplaced"] == {
        kind: int(kind == name) for kind in ("suggestions", "procedures")
    }
    first = name == "suggestions"
    assert report["first_does_not_begin_as_typed"] == 1 + first
    assert report["while_another_suggestion_does"] == int(first)
    assert report["by_match_type"] == ({"partial_tokens": 1} if first else {})
