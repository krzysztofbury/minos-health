import json
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from minos.domain.morphology import PolishMorphology
from minos.store.word_index import WordIndex
from scripts.generate_name_vocabulary import (
    ANSWER_CHARS_PER_CODE,
    Context,
    Procedure,
    Proposal,
    complete,
    finished,
    judge,
    local_client,
    local_endpoint,
    normal_term,
    parse,
    prompt,
    proposals,
)

BATCH = (
    Procedure("47.09", "Inne wycięcie wyrostka robaczkowego", ""),
    Procedure("81.51", "Całkowita wymiana stawu biodrowego", "Wymiana stawu"),
)


def test_each_code_gets_its_names_and_a_dash_means_none() -> None:
    text = "47.09: appendektomia; usunięcie wyrostka\n81.51: -\n12.34: obca"
    assert parse(BATCH, text) == {
        "47.09": ["appendektomia", "usunięcie wyrostka"],
        "81.51": [],
    }


def test_a_repeated_code_prefix_is_read_once() -> None:
    assert parse(BATCH, "47.09: 47.09: appendektomia") == {"47.09": ["appendektomia"]}


def test_reading_stops_when_every_code_is_answered_or_one_repeats() -> None:
    assert not finished(BATCH, "47.09: appendektomia\n81.5")
    assert finished(BATCH, "47.09: a\n81.51: b\n")
    assert finished(BATCH, "47.09: a\n47.09: a\n")


def test_a_prompt_lists_each_code_with_its_parent_title() -> None:
    text = prompt(BATCH)
    assert (
        "81.51: Całkowita wymiana stawu biodrowego (nadrzędna: Wymiana stawu)" in text
    )
    assert "47.09: Inne wycięcie wyrostka robaczkowego (nadrzędna: -)" in text


def test_a_term_is_polish_letters_in_at_most_three_words() -> None:
    assert normal_term(" Endoprotezoplastyka-biodra. ") == "endoprotezoplastyka biodra"
    assert normal_term("TURP") == "turp"
    assert normal_term("stent DES 2") is None
    assert normal_term("wymiana (całkowita)") is None
    assert normal_term("balon tnący®") is None
    assert normal_term("wymiana stawu biodrowego całkowita") is None


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11435/v1",
        "http://localhost:8080/v1/",
        "http://192.168.1.20:8000/v1",
        "http://[::1]:9000/v1",
    ],
)
def test_a_loopback_or_private_endpoint_is_accepted(url: str) -> None:
    assert local_endpoint(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/v1",
        "http://8.8.8.8/v1",
        "http://intranet/v1",
        "ftp://127.0.0.1/v1",
        "http://user:secret@127.0.0.1/v1",
        "http://127.0.0.1/v1?next=1",
        "http://127.0.0.1/v1#part",
        "http://169.254.169.254/v1",
        "http://[fe80::1]/v1",
        "http://0.0.0.0:8000/v1",
    ],
)
def test_a_public_named_or_unusual_endpoint_is_refused(url: str) -> None:
    with pytest.raises(SystemExit):
        _ = local_endpoint(url)


class _NoContent(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(204)
        self.end_headers()


def test_the_client_ignores_a_proxy_in_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HTTP_PROXY", "http_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _NoContent)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with local_client() as client:
            response = client.get(f"http://127.0.0.1:{server.server_port}/")
        assert response.status_code == 204
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_an_answer_past_its_length_cap_stops_the_run() -> None:
    event = json.dumps({"choices": [{"delta": {"content": "x" * 100}}]})
    chunks = 2 * ANSWER_CHARS_PER_CODE * len(BATCH) // 100
    body = f"data: {event}\n\n".encode() * chunks
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    with httpx.Client(transport=transport) as client, pytest.raises(SystemExit):
        _ = complete(client, "http://127.0.0.1", {}, "local", BATCH)


def test_a_batch_answer_within_its_codes_cap_is_read_whole() -> None:
    event = json.dumps({"choices": [{"delta": {"content": "x" * 100}}]})
    chunks = 9 * ANSWER_CHARS_PER_CODE * len(BATCH) // 1000
    body = f"data: {event}\n\n".encode() * chunks
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    with httpx.Client(transport=transport) as client:
        text, read = complete(client, "http://127.0.0.1", {}, "local", BATCH)
    assert (len(text), read) == (len("47.09:") + 100 * chunks, chunks)


def test_answers_merge_each_term_across_codes_and_mark_abbreviations() -> None:
    answers = {"47.09": ["Appendektomia", "APP"], "47.01": ["appendektomia"]}
    assert proposals(answers) == [
        Proposal("app", frozenset({"47.09"}), True),
        Proposal("appendektomia", frozenset({"47.01", "47.09"}), False),
    ]


def test_a_diagnosis_term_may_rename_words_another_category_reads() -> None:
    titles = {
        "C50.9": "Nowotwór złośliwy piersi, nieokreślony",
        "D05.9": "Rak in situ piersi, nieokreślony",
    }
    codes = list(titles)
    procedure = Context(
        titles,
        {},
        len(codes),
        index := WordIndex.build(
            [(titles[code].casefold(), 1.0) for code in codes], {}
        ),
        (index,),
        {position: (code,) for position, code in enumerate(codes)},
        lambda code: code[:3],
        PolishMorphology(),
        frozenset(),
    )
    proposal = Proposal("rak piersi", frozenset({"C50.9"}), False)
    assert judge(procedure, proposal)[0] == "dictionary_reads_other_family"
    diagnosis = replace(procedure, renames_read_words=True)
    assert judge(diagnosis, proposal) == (
        "kept",
        "nowotwór złośliwy piersi nieokreślony",
    )
