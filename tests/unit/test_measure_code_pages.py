from scripts.measure_code_pages import Page, near_copies, reachable, read_page


def test_only_links_and_text_inside_main_count() -> None:
    page = read_page(
        "/slowniki/icd-10/A00",
        '<nav><a href="/slowniki/icd-10/B00">menu</a></nav><main>jeden dwa trzy'
        + ' <a href="/slowniki/icd-10/A00">cztery</a>'
        + ' <a href="/slowniki/icd-10/A01">pięć</a> sześć'
        + ' <a href="/slowniki/icd-10/A00/jgp/2026-07-01">dzień</a></main>',
    )

    assert page.links == {"/slowniki/icd-10/A01"}
    assert len(page.runs) == 3


def test_reachability_follows_links_and_ends_on_a_cycle() -> None:
    pages = {
        "a": Page("a", links={"b", "elsewhere"}),
        "b": Page("b", links={"a"}),
        "c": Page("c", links={"a"}),
    }

    assert reachable({"a", "elsewhere"}, pages) == {"a", "b"}


def test_near_copies_count_from_nine_tenths_alike() -> None:
    whole = set(range(10))

    assert near_copies([Page("a", whole), Page("b", whole - {0})]) == 2
    assert near_copies([Page("a", whole), Page("b", whole - {0, 1})]) == 0
    assert near_copies([Page("a", whole)]) == 0
