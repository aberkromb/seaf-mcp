"""M07 contract and REST integration with a mocked ArchTool."""

import json
import os
from pathlib import Path
import sys

import httpx
import pytest
import respx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seaf_mcp.config import Config
from seaf_mcp.endpoint_catalog import load_catalog
from seaf_mcp.jsonata_preflight import preflight
from seaf_mcp.seaf_tools import _business_question_file
from seaf_mcp.server import SeafMCPServer

BASE = "http://seaf.test"
JSONATA = f"{BASE}/seaf-core/api/core/storage/jsonata"
TOOL = "answer_business_question"
CHANGE = "demo.change.smb_monthly"
SYSTEM = "demo.app_system.billing"
DATE = "2027.06.30"
BATCH = {"question": "all", "change": CHANGE, "system": SYSTEM, "date": DATE}
NUMBERS = list(range(1, 15))
FILES = {number: f"q{number:02}.jsonata" for number in NUMBERS}

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def server(request):
    s = SeafMCPServer(Config(api_base_url=BASE, max_response_chars=getattr(request, "param", 50000),
                             _env_file=None), load_catalog(ROOT / "endpoints.json"))
    s.rest_client.retry_delays = ()
    try:
        yield s
    finally:
        await s.cleanup()


def sample(number):
    answer = ({"system": {"id": SYSTEM}, "date": DATE, "paths": [], "note": "Нет трассы"}
              if number == 14 else {"id": f"demo.answer.{number}"})
    return {"question": f"Вопрос {number}", "answer": [answer], "unknown": []}


class FakePortal:
    def __init__(self, router):
        self.bodies = []
        self.business = True
        self.catalog_status = 200
        self.sections = []
        self.targets = {"change_exists": True, "system_exists": True}
        self.failed = set()
        self.results = {n: sample(n) for n in NUMBERS}
        self.expressions = {
            f"({_business_question_file(filename).read_text(encoding='utf-8')}\n))": n
            for n, filename in FILES.items()
        }
        self.asked = []
        router.post(JSONATA).mock(side_effect=self.reply)

    def reply(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        query = body["query"]
        if query.startswith("($root := $keys($);"):
            return httpx.Response(self.catalog_status, json={
                "root_keys": ["seaf.company.business.changes" if self.business else "seaf.company.systems"],
                "sections": self.sections,
            })
        if query.startswith('({"change_exists":'):
            return httpx.Response(200, json=self.targets)
        prefix, expr = query.split("\n", 1)
        assert prefix == ('($change := $params.change; $system := $params.system; $date := $params.date; '
                          '$objects := $parsesource({"source": "seaf.ds.objects"}); '
                          '$assert($type($objects) = "object", "seaf.ds.objects: ожидался объект");')
        number = self.expressions[expr]
        self.asked.append(number)
        if number in self.failed:
            return httpx.Response(400, json={"error": {"code": "D3141", "message": "Question failed"}})
        result = self.results[number]
        if isinstance(result, bytes):
            return httpx.Response(200, headers={"content-type": "application/json"}, content=result)
        return httpx.Response(200, json=result)


@pytest.fixture
def portal():
    with respx.mock(assert_all_called=False) as router:
        yield FakePortal(router)


@pytest.mark.skipif(not os.getenv("SEAF_METAMODEL_PATH"), reason="SEAF_METAMODEL_PATH not set")
def test_vendored_questions_and_license_match_source():
    root = Path(os.environ["SEAF_METAMODEL_PATH"])
    upstream = root / "_metamodel_/seaf-company-business/__dev__/tools/questions"
    for filename in [*FILES.values(), "expected.json"]:
        assert _business_question_file(filename).read_bytes() == (upstream / filename).read_bytes(), filename
    assert _business_question_file("LICENSE-seaf-metamodel").read_bytes() == (root / "LICENSE").read_bytes()


@pytest.mark.parametrize("filename", FILES.values())
def test_vendored_question_passes_preflight(filename):
    assert preflight(_business_question_file(filename).read_text(encoding="utf-8")) is None


async def test_params_are_separate_from_query(server, portal):
    args = {"change": 'example.change."\\шаблон', "system": "example.system.'ид", "date": DATE}
    text = await server._execute_tool(TOOL, {"question": "all", **args})
    assert [r["question"] for r in json.loads(text)] == NUMBERS
    assert len(portal.bodies) == 16
    catalog, validation, *questions = portal.bodies
    assert set(catalog) == {"query"}
    assert validation["params"] == {key: args[key] for key in ("change", "system")}
    for body in questions:
        assert body["params"] == args
    for body in portal.bodies:
        assert all(value not in body["query"] for value in args.values())


async def test_run_jsonata_keeps_original_body_without_params(server):
    with respx.mock as router:
        route = router.post(JSONATA).respond(200, json={"ok": True})
        assert await server.run_jsonata("x") == {"ok": True}
        assert await server.run_jsonata("x", {}) == {"ok": True}
        assert [json.loads(call.request.content) for call in route.calls] == [
            {"query": "(x)"}, {"query": "(x)", "params": {}},
        ]


async def test_batch_with_only_change_skips_question_14_and_leaves_default_date(server, portal):
    rows = json.loads(await server._execute_tool(TOOL, {"question": "all", "change": CHANGE}))
    assert [r["question"] for r in rows] == NUMBERS
    assert all(r["title"] and r["answer"] == sample(r["question"])["answer"] and r["unknown"] == []
               for r in rows[:-1])
    assert rows[-1] == {"question": 14, "title": "Чему служит система SEAF на дату и в каком охвате",
                        "skipped": "нужны system и date"}
    assert portal.asked == NUMBERS[:-1] and len(portal.bodies) == 15
    assert all(body["params"] == {"change": CHANGE} for body in portal.bodies[1:])


@pytest.mark.parametrize("present", [{"system": SYSTEM}, {"date": DATE}])
async def test_batch_with_one_of_system_and_date_skips_question_14(server, portal, present):
    rows = json.loads(await server._execute_tool(TOOL, {"question": "all", "change": CHANGE, **present}))
    assert rows[-1]["skipped"] == "нужны system и date"
    assert portal.asked == NUMBERS[:-1]


async def test_batch_retains_other_rows_after_http_failure(server, portal):
    portal.failed.add(3)
    rows = json.loads(await server._execute_tool(TOOL, BATCH))
    assert portal.asked == [r["question"] for r in rows] == NUMBERS
    assert [r["question"] for r in rows if "error" in r] == [3]
    assert "HTTP 400" in rows[2]["error"] and "Question failed" in rows[2]["error"]
    assert all(r["title"] and r["answer"] == sample(r["question"])["answer"] for r in rows if r["question"] != 3)


@pytest.mark.parametrize(("result", "error"), [
    (None, "пустой ответ без unknown"),
    ({"question": "Вопрос 13", "answer": [], "unknown": []}, "пустой ответ без unknown"),
    ({**sample(13), "question": " "}, "неверный формат"),
    ({**sample(13), "answer": [False]}, "неверный формат"),
    ({**sample(13), "answer": [" "]}, "неверный формат"),
    ({**sample(13), "unknown": {}}, "неверный формат"),
    ({**sample(13), "unknown": [{"what": "Неизвестно"}]}, "неверный формат"),
    ({**sample(13), "unknown": [{"what": "Неизвестно", "investigator": " "}]}, "неверный формат"),
])
async def test_malformed_or_empty_response_is_an_item_error(server, portal, result, error):
    portal.results[13] = result
    rows = json.loads(await server._execute_tool(TOOL, BATCH))
    assert error in rows[12]["error"] and rows[13]["answer"] == sample(14)["answer"]


async def test_unknown_with_no_answer_is_valid(server, portal):
    unknown = [{"what": "Нет данных", "investigator": "demo.role.owner"}]
    portal.results[4].update(answer=[], unknown=unknown)
    row = json.loads(await server._execute_tool(TOOL, {"question": 4, "change": CHANGE}))
    assert row["answer"] == [] and row["unknown"] == unknown


@pytest.mark.parametrize("date", ["2027", 2027, "2027Q4", "2024.02.29", "2024.02.29 23:59:59"])
async def test_question_14_accepts_all_seaf_date_formats_without_change(server, portal, date):
    row = json.loads(await server._execute_tool(TOOL, {"question": 14, "system": SYSTEM, "date": date}))
    assert row["question"] == 14 and row["unknown"] == []
    assert row["answer"] == portal.results[14]["answer"]
    assert portal.asked == [14]
    assert portal.bodies[1]["params"] == {"system": SYSTEM}
    assert portal.bodies[2]["params"] == {"system": SYSTEM, "date": date}


@pytest.mark.parametrize("date", ["not-a-date", "0000", "2027Q0", "2027Q5", "2027-01-01", "2027.1.01",
                                 "2027.02.29", "2027.01.01 25:00:00", "2027.01.01 00:00:60", True])
async def test_invalid_dates_fail_before_any_rest_call(server, portal, date):
    text = await server._execute_tool(TOOL, {**BATCH, "date": date})
    assert "date" in json.loads(text)["error"]
    assert portal.bodies == []


@pytest.mark.parametrize(("args", "parameter"), [
    ({"question": 1}, "change"), ({"question": 13}, "change"), ({"question": "all"}, "change"),
    ({"question": 14, "date": DATE}, "system"), ({"question": 14, "system": SYSTEM}, "date"),
    ({"question": 1, "change": "  "}, "change"), ({"question": 14, "date": DATE, "system": 42}, "system"),
    *[({"question": v, "change": CHANGE}, "question") for v in (True, 0, 15, 2.5, "14", "ALL")],
])
async def test_bad_arguments_fail_before_any_rest_call(server, portal, args, parameter):
    assert parameter in json.loads(await server._execute_tool(TOOL, args))["error"]
    assert portal.bodies == []


@pytest.mark.parametrize("key", ["change", "system"])
async def test_unknown_ids_fail_with_one_existence_check_and_no_question(server, portal, key):
    portal.targets[f"{key}_exists"] = False
    row = json.loads(await server._execute_tool(TOOL, {**BATCH, key: "example.missing"}))
    assert key in row["error"] and "example.missing" in row["error"] and "не найден" in row["error"]
    assert len(portal.bodies) == 2 and portal.asked == []


async def test_without_module_and_portal_error_are_distinct(server, portal):
    portal.catalog_status = 503
    row = json.loads(await server._execute_tool(TOOL, BATCH))
    assert "HTTP 503" in row["error"] and "не подключён" not in row["error"]
    portal.catalog_status = 200
    portal.business = False
    row = json.loads(await server._execute_tool(TOOL, BATCH))
    assert row == {"error": "Бизнес-модуль не подключён: нет разделов seaf.company.business.*"}
    assert len(portal.bodies) == 2 and portal.asked == []


async def test_malformed_section_catalog_is_a_portal_error(server, portal):
    portal.sections = [{}]
    row = json.loads(await server._execute_tool(TOOL, BATCH))
    assert "Invalid section catalog response" in row["error"] and "не подключён" not in row["error"]
    assert len(portal.bodies) == 1 and portal.asked == []


@pytest.mark.parametrize("server", [3000], indirect=True)
async def test_batch_omits_only_largest_answer_if_enough(server, portal):
    portal.results[1]["answer"] = ["А" * 500, "Б" * 600]
    portal.results[2]["answer"] = ["А" * 1000, "Б" * 1200]
    portal.results[2]["unknown"] = [{"what": "Уточнить статус", "investigator": "demo.role.owner"}]
    text = await server._execute_tool(TOOL, BATCH)
    assert len(text) <= 3000
    rows = json.loads(text)
    assert [r["question"] for r in rows] == NUMBERS
    assert [r["question"] for r in rows if "omitted" in r] == [2]
    assert rows[0]["answer"] == portal.results[1]["answer"]
    assert "answer" not in rows[1] and rows[1]["answer_count"] == 2
    assert rows[1]["omitted"] == "вызовите answer_business_question(question=2)"
    assert rows[1]["unknown"] == portal.results[2]["unknown"]
    assert all(r["answer"] == sample(r["question"])["answer"] for r in rows[2:])


@pytest.mark.parametrize("server", [3000], indirect=True)
async def test_batch_omits_unknown_only_after_answers(server, portal):
    portal.results[1]["answer"] = ["А" * 1800]
    portal.results[2]["unknown"] = [{"what": "Б" * 3500, "investigator": "demo.role.owner"}]
    text = await server._execute_tool(TOOL, BATCH)
    assert len(text) <= 3000
    rows = json.loads(text)
    assert [r["question"] for r in rows] == NUMBERS
    assert "answer" not in rows[0] and rows[0]["answer_count"] == 1
    assert rows[0]["unknown"] == []
    assert "unknown" not in rows[1] and rows[1]["unknown_count"] == 1
    assert rows[1]["answer"] == portal.results[2]["answer"]
    assert rows[1]["omitted"] == "вызовите answer_business_question(question=2)"


@pytest.mark.parametrize("server", [1000, 0], indirect=True)
async def test_batch_minimum_cap_falls_back_and_zero_cap_preserves_everything(server, portal):
    for number, result in portal.results.items():
        if number == 14:
            result["answer"][0]["note"] = "О" * 3700
        else:
            result["answer"] = ["О" * 3700]
        result["unknown"] = [{"what": "Н" * 3000, "investigator": "demo.role.owner"}]
    text = await server._execute_tool(TOOL, BATCH)
    data = json.loads(text)
    if server.config.max_response_chars:
        assert len(text) <= 1000 and data["error"] and data["hint"] == "вызывайте вопросы по одному"
    else:
        assert len(text) > 50000 and [r["question"] for r in data] == NUMBERS
        assert all("omitted" not in row and row["answer"] == portal.results[row["question"]]["answer"]
                   and row["unknown"] == portal.results[row["question"]]["unknown"] for row in data)


@pytest.mark.parametrize("server", [1913], indirect=True)
async def test_batch_can_omit_both_fields_when_only_the_shared_hint_saves_space(server, portal):
    for number in NUMBERS[:-1]:
        portal.results[number]["answer"] = ["А" * 45]
    portal.results[1]["unknown"] = [{"what": "Н" * 2000, "investigator": "demo.role.owner"}]
    text = await server._execute_tool(TOOL, {"question": "all", "change": CHANGE})
    rows = json.loads(text)
    assert len(text) == server.config.max_response_chars
    assert [row["question"] for row in rows] == NUMBERS
    assert rows[0] == {"question": 1, "title": "Цель и путь от рычага до целевого показателя",
                       "omitted": "вызовите answer_business_question(question=1)",
                       "answer_count": 1, "unknown_count": 1}
    assert all(row["answer"] == ["А" * 45] and row["unknown"] == [] for row in rows[1:-1])
    assert "skipped" in rows[-1]


@pytest.mark.parametrize("server", [3000], indirect=True)
@pytest.mark.parametrize("size", [2800, 3100])
async def test_single_followup_after_omission_returns_valid_json(server, portal, size):
    portal.results[14]["answer"][0]["note"] = "Н" * size
    rows = json.loads(await server._execute_tool(TOOL, BATCH))
    assert rows[13]["omitted"] == "вызовите answer_business_question(question=14)"
    text = await server._execute_tool(TOOL, {"question": 14, "system": SYSTEM, "date": DATE})
    row = json.loads(text)
    assert len(text) <= server.config.max_response_chars
    assert row["question"] == 14 and row["title"] == rows[13]["title"]
    if size < server.config.max_response_chars:
        assert row["answer"] == portal.results[14]["answer"]
        assert len(json.dumps(row, ensure_ascii=False, indent=2)) > server.config.max_response_chars
    else:
        assert row["error"] and row["hint"] == "увеличьте MAX_RESPONSE_CHARS"


@pytest.mark.parametrize("trace", [{}, {**sample(14)["answer"][0], "paths": None}])
async def test_system_trace_requires_a_complete_shape(server, portal, trace):
    portal.results[14]["answer"] = [trace]
    row = json.loads(await server._execute_tool(TOOL, {"question": 14, "system": SYSTEM, "date": DATE}))
    assert row["question"] == 14 and "неверный формат трассы" in row["error"]


async def test_unrepresentable_json_number_is_an_item_error(server, portal):
    portal.results[4] = b'{"question":"Q4","answer":[{"nested":{"number":1e400}}],"unknown":[]}'
    text = await server._execute_tool(TOOL, BATCH)

    def reject_constant(token):
        pytest.fail(f"Non-JSON constant: {token}")

    rows = json.loads(text, parse_constant=reject_constant)
    assert [row["question"] for row in rows] == NUMBERS
    assert "неверное представление числа" in rows[3]["error"]
    assert rows[4]["answer"] == sample(5)["answer"]


@pytest.mark.parametrize("server", [2018], indirect=True)
async def test_unknown_omissions_do_not_remove_short_answers_if_they_fit(server, portal):
    for number in NUMBERS[:-1]:
        portal.results[number]["answer"] = ["А" * 45]
    for number, size in ((1, 2000), (2, 450)):
        portal.results[number]["unknown"] = [{"what": "Н" * size, "investigator": "demo.role.owner"}]
    text = await server._execute_tool(TOOL, {"question": "all", "change": CHANGE})
    rows = json.loads(text)
    assert len(text) == server.config.max_response_chars
    assert [row["question"] for row in rows] == NUMBERS
    assert [row["question"] for row in rows if "unknown_count" in row] == [1, 2]
    assert all(row["answer"] == portal.results[row["question"]]["answer"] and "answer_count" not in row
               for row in rows[:-1])
    assert "skipped" in rows[-1]
