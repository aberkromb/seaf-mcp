# M06. `list_problems`

| | |
|---|---|
| Статус | не начата |
| Зависит от | M01 |
| Можно параллельно с | M02, M03, M07 |
| Результат | Tool, который показывает проблемы валидаторов портала с фильтрами и расшифровывает правила бизнес-модуля |

## Прочитать перед началом

- Спецификация модуля: §10.1 (режимы, принятые пробелы, отключение правил), §10.2 (формат проблемы), §10.3–10.4 (структурные правила и R-01…R-18).
- `seaf-metamodel/docs/business-module/registry.yaml → validators` — ID, uid и заголовки.
- В этом репозитории: `endpoints.json` (`GET /seaf-core/api/core/storage/problems/`), `tool_factory.py`, `server.py` (как высокоуровневые tools вызывают REST).
- Фикстура `problems.json` (M01).

## Объём

Входит:

0. **Доступ к REST.** `SeafTools` сейчас умеет только POST JSONata и датасеты. В `server.py` добавить метод чтения `/storage/problems/` через `rest_client` (по образцу `run_dataset`) и передать его в `SeafTools` необязательным аргументом конструктора, чтобы существующие вызовы не сломались.

1. Tool `list_problems(group?, rule_id?, object_id?, mode?, include_empty?, limit?)`:
   - источник — `GET /seaf-core/api/core/storage/problems/`, ответ `[{id, title, items[]}]`;
   - `group` — префикс `id` валидатора, например `seaf.metamodel.business`;
   - `rule_id` (`R-06`, `schema`), `object_id`, `mode` (`Пробел`, `Условие допуска`, `Нарушение`) — фильтры по полям элементов (§10.2); у валидаторов других пакетов этих полей может не быть — тогда фильтр их просто не пропускает;
   - по умолчанию только валидаторы с непустыми `items`; `include_empty: true` показывает все;
   - ответ: `summary: [{validator, title, count}]`, `items` (до `limit`, по умолчанию 50) и `total`.
2. Статическая таблица `src/seaf_mcp/data/business_rules.json`: для `schema`, `refs`, `provenance`, R-01…R-18 — `validator_id`, `uid`, `title`, «что проверяет», «что исправить» (из §10.3–10.4). Для валидаторов модуля ответ добавляет `rule` из таблицы.
3. **Прогрев.** Если портал вернул пустой массив (нет ни одного валидатора, даже с пустыми `items`) или запрос завершился таймаутом, tool отвечает `{"error": ..., "hint": "портал, возможно, ещё прогревается: повторите через несколько минут"}`, а не `total: 0`. Если модуль подключён (`has_business_module()`, M02), но в ответе нет ни одного валидатора `seaf.metamodel.business.*`, в ответ добавляется `note` о том же. «Проблем нет» (`total: 0`) — только когда валидаторы в ответе есть и у всех пустые `items`.
4. Сырой `get_seaf_core_api_core_storage_problems` остаётся.
5. Описание tool; аннотация read-only.

Не входит:

- запуск отдельных валидаторов и негативных фикстур;
- изменение конфигурации правил на портале.

## Файлы

```
src/seaf_mcp/server.py
src/seaf_mcp/seaf_tools.py       (или новый модуль problems.py, подключённый в seaf_tools)
src/seaf_mcp/data/business_rules.json
tests/test_problems.py
tests/test_tool_descriptions.py
tests/test_tool_annotations.py
tests/test_integration_business.py
```

## Критерии приёмки

1. Счётчики, фильтры `group`, `rule_id`, `object_id`, `mode` и `limit` верны (unit-тесты). На демо у всех валидаторов модуля пустые `items`, поэтому `problems.json` проверяет только форму ответа и `total: 0` для группы модуля. Для фильтров — синтетические элементы в самом тесте: формат из §10.2, ID `demo.*`, все три режима, хотя бы один элемент без `rule_id`.
2. `business_rules.json` покрывает все 21 валидатор реестра; тест сверяет ID и uid с `registry.yaml` при заданном `SEAF_METAMODEL_PATH`.
3. На стенде с демо `list_problems(group="seaf.metamodel.business")` — `total: 0`.
4. На портале без модуля tool работает для остальных групп.
5. Unit-тесты на прогрев: пустой массив и таймаут дают `error` с `hint`; модуль подключён, а валидаторов `seaf.metamodel.business.*` нет — `note`; все `items` пустые — `total: 0` без `note`.

## Проверка

```bash
.venv/bin/pytest tests/test_problems.py
SEAF_METAMODEL_PATH=<seaf-metamodel> .venv/bin/pytest tests/test_problems.py
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено. Удалось ли проверить ненулевой ответ (например, на негативной фикстуре R-05)._
