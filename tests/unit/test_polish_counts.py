import shutil
import subprocess
from pathlib import Path

import pytest

from minos.domain import jgp_conditions as c
from minos.http.jgp_condition_pages import _payload  # pyright: ignore[reportPrivateUsage]
from minos.http.pages import plural_pl

ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize(
    ("count", "form"),
    [
        (1, "grupa"),
        (2, "grupy"),
        (5, "grup"),
        (12, "grup"),
        (13, "grup"),
        (14, "grup"),
        (22, "grupy"),
        (25, "grup"),
        (112, "grup"),
    ],
)
def test_a_count_takes_the_polish_form_its_last_digits_ask_for(
    count: int, form: str
) -> None:
    assert plural_pl(count, "grupa", "grupy", "grup") == form


@pytest.mark.parametrize(
    ("lists", "procedures", "text"),
    [
        (2, 3, "co najmniej 2 różne listy i 3 procedury"),
        (5, 22, "co najmniej 5 różnych list i 22 procedury"),
        (22, 25, "co najmniej 22 różne listy i 25 procedur"),
    ],
)
def test_list_coverage_counts_agree_with_their_numbers(
    lists: int, procedures: int, text: str
) -> None:
    node = c.Condition(
        1,
        "A01",
        "procedure_list_coverage",
        c.ListCoverage((0,), lists, procedures),
        (1,),
        "proposed",
        None,
    )
    assert _payload(node, {0: "lista"}) == f"lista; {text}"


def test_page_scripts_share_one_plural_rule() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the page script suite")
    completed = subprocess.run(
        [node, "--test", "tests/js/plural.test.mjs"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
