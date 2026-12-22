# M07. `answer_business_question`

| | |
|---|---|
| Статус | не начата |
| Зависит от | M01 |
| Можно параллельно с | M02, M03, M06 |
| Результат | Четырнадцать проверенных вопросов модели исполняются одним вызовом tool |

## Прочитать перед началом

- Спецификация модуля: §12 (вопросы, входы, ожидаемые ответы на демо).
- `seaf-metamodel/_metamodel_/seaf-company-business/__dev__/tools/questions/README.md` — контракт запроса: переменные `$change`, `$system`, `$date`, `$objects`; формат `{question, answer, unknown}`.
- `seaf-metamodel/_metamodel_/seaf-company-business/__dev__/tools/lib/archtool.mjs` — обёртка для API ArchTool.
- `questions/expected.json` — ожидания на демо.
- В этом репозитории: `rest_client.py` (POST `/jsonata`), `jsonata_preflight.py`, `pyproject.toml` (`package-data`).

## Объём

Входит:

1. **Данные.** Копия `q01.jsonata` … `q14.jsonata` и `expected.json` в `src/seaf_mcp/data/business_questions/`; `questions.json` — номер, заголовок вопроса из §12, обязательные параметры. В `pyproject.toml` добавить `data/business_questions/*` в `package-data` (сейчас там только `data/*`).
2. **Tool** `answer_business_question(question, change?, system?, date?)`:
   - `question` — число 1–14 или `"all"`;
   - для 1–13 обязателен `change`; для 14 — `system` и `date`; для 13 `date` необязателен (по умолчанию дата правил портала);
   - выражение собирается как в `archtool.mjs`: `$change := $params.change; $system := $params.system; $date := $params.date; $objects := $parsesource({"source": "seaf.ds.objects"}); (<текст qNN>)`, отправляется POST с `params`. Для этого `run_jsonata` в `server.py` получает необязательный аргумент `params`; без него тело запроса прежнее;
   - ответ — `{question, title, answer, unknown}`; при `"all"` — массив, ошибка одного вопроса возвращается в его элементе и не роняет остальные;
   - `"all"` требует `change`. Если не переданы `system` или `date`, вопрос 14 не запускается, а его элемент — `{question: 14, title, skipped: "нужны system и date"}`; остальные 13 исполняются;
   - **размер ответа `"all"`.** На демо это около 46 тыс. символов компактного JSON и около 70 тыс. с отступами, которые ставит сервер, при `MAX_RESPONSE_CHARS` 50 000. Поэтому для `"all"` обработчик возвращает готовую строку компактного JSON. Если она длиннее лимита, у самых больших ответов `answer` заменяется на `omitted: "вызовите answer_business_question(question=N)"` и `answer_count`, пока строка не уложится; `unknown` и остальные ответы сохраняются. Если и этого мало, тем же способом сокращается `unknown` (`unknown_count`). Результат — всегда целый JSON. При лимите 0 ничего не сокращается;
   - без модуля — ошибка из правила 1 README; несуществующий `change` — понятная ошибка до запуска 13 запросов (одна проверка существования).
3. Описание tool: когда вызывать (вопросы об изменении, его вариантах, эффекте, рисках, трассе системы к цели), что вернёт, дальше — `get_entity` / `get_relations` по ID из ответа.

Не входит:

- новые вопросы сверх 14;
- офлайн-исполнение запросов.

## Файлы

```
src/seaf_mcp/server.py
src/seaf_mcp/seaf_tools.py
src/seaf_mcp/data/business_questions/q01.jsonata … q14.jsonata
src/seaf_mcp/data/business_questions/expected.json
src/seaf_mcp/data/business_questions/questions.json
pyproject.toml
tests/test_business_questions.py
tests/test_tool_descriptions.py
tests/test_tool_annotations.py
tests/test_integration_business.py
```

## Критерии приёмки

1. Тест синхронности: при заданном `SEAF_METAMODEL_PATH` тексты `qNN.jsonata` и `expected.json` совпадают с исходными побайтно; без переменной — skip.
2. Все 14 текстов проходят `preflight` (на случай, если агент возьмёт их за образец).
3. Значения пользователя попадают в запрос только через `params` (unit-тест на перехваченном теле запроса).
4. Интеграция: `answer_business_question("all", change="demo.change.smb_monthly", system="demo.app_system.billing", date="2027.06.30")` выполняет все ожидания `expected.json` по правилам `questions/README.md`: строки `answer_contains` и `unknown_contains` встречаются в сериализованных `answer` и `unknown`, образцы `answer_objects` и `unknown_objects` (сейчас 10 записей) совпадают по всем полям с одним объектом результата, в том числе вложенным. Проверку образцов реализовать в тесте, а не пропускать. Прогон — с `max_response_chars=0`, чтобы ответы не сокращались.
5. Установленный пакет (`pip install .`) находит файлы вопросов.
6. `"all"` только с `change` — 13 ответов и элемент вопроса 14 с `skipped` (unit-тест).
7. `"all"` при превышении лимита — разбираемый JSON не длиннее `MAX_RESPONSE_CHARS`, в нём есть элементы всех 14 вопросов, у сокращённых — `omitted` и `answer_count` (unit-тест через `_execute_tool`).

## Проверка

```bash
.venv/bin/pytest tests/test_business_questions.py
SEAF_METAMODEL_PATH=<seaf-metamodel> .venv/bin/pytest tests/test_business_questions.py
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено. Время прогона и размер ответа `"all"` на стенде._
