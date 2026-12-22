# M01. Стенд, фикстуры, интеграционный тест

| | |
|---|---|
| Статус | готова |
| Зависит от | — |
| Можно параллельно с | — |
| Результат | Закреплённые стенды ArchTool с бизнес-модулем и без него, снимки ответов портала в `tests/fixtures/business/`, эталон ответов MCP без модуля, каркасы двух интеграционных тестов |

Остальные задачи пишут unit-тесты на этих фикстурах и интеграционные проверки — в этот файл.

## Прочитать перед началом

- [`../README.md`](../README.md) — «Факты стенда», правила 2 и 9.
- `seaf-metamodel/README.md`, раздел «Быстрый старт» — запуск ArchTool.
- `seaf-metamodel/_metamodel_/seaf-company-business/__dev__/tools/questions/README.md`, раздел «ArchTool».
- `seaf-metamodel/docs/business-module/registry.yaml`: `entities`, `objects`, `links`, `patches`, `version_refs`, `target_sets`.
- В этом репозитории: `tests/test_integration_portal.py` (образец интеграционного теста), `tests/fixtures/datasets/README.md`, `tests/fixtures/jsonata/README.md` (образец описания фикстур).

## Объём

Входит:

1. **Стенд.** Инструкция в `tests/fixtures/business/README.md`: образ `seaf/seaf-archtool-core` по digest (`@sha256:…`, не `latest`) с явной платформой `linux/amd64` (на arm64 — через эмуляцию), копия `seaf-metamodel` на конкретном коммите, смонтированная только для чтения, `VUE_APP_DOCHUB_ROOT_MANIFEST` на её `dochub.yaml`, свой порт (по умолчанию `127.0.0.1:18090`). Digest и коммит записать в инструкцию и отчёт. Готовность проверяется раздельно: JSONata — `GET /seaf-core/api/core/storage/versions` и непустой `$count($keys($lookup($, "seaf.company.business.changes")))`; валидаторы — в `/problems/` есть все 21 `seaf.metamodel.business.*` из реестра. Прогрев около 9 минут. Если на машине уже работает чужой стенд, его разрешено использовать только на чтение: не останавливать и не перезапускать.
2. **Скрипт снимка** `tests/fixtures/business/snapshot.py` — только запросы чтения, адрес из аргумента. Публикуемые фикстуры снимаются только с демо-стенда из п. 1: скрипт проверяет, что в `changes` лежат одни `demo.*`, а перед записью — что в снимках нет посторонних ID объектов, иначе завершается ошибкой и ничего не пишет. Он сохраняет:
   - `manifest_schema.json` — `$manifestschema()`, суженная до 23 разделов модуля, пяти пропатченных (`seaf.company.change.goals`, `seaf.company.ba.clients`, `ba.products`, `ba.channels`, `ba.processes`), одного раздела с `patternProperties`-картой (`seaf.company.systems`, ради `integrations`) и всех `$defs`, на которые они ссылаются (транзитивно). `$ref` на `#/$rels/…` остаются как есть, даже если раздел-цель в снимок не вошёл; содержимое `$rels` не сохраняется;
   - `objects.json` — `demo.option.smb_monthly.v1`, `demo.plan.smb_monthly.p1`, `demo.evidence.smb_monthly.e1`, `demo.metric.revenue`, `demo.target.smb_regions`, `demo.change.smb_monthly` с указанием раздела;
   - `targets_index.json` — `[{id, section, title}]` для всех ID, на которые ссылаются объекты из `objects.json` (у `demo.option.smb_monthly.v1` 46 из 48 целей в `objects.json` не входят);
   - `incoming.json` — кандидаты на входящие связи `demo.metric.revenue` и `demo.target.smb_regions` в форме ответа запроса из `get_relations`: `{раздел: [{id, v}]}`;
   - `entities.json` — `{раздел: {title, description}}` из `$.entities` для разделов из схемы;
   - `problems.json` — строки `GET /seaf-core/api/core/storage/problems/` с ID `seaf.metamodel.business` и `seaf.metamodel.business.*`; остальные группы не публикуются;
   - `versions.json` — ответ `/versions` (какой версией ядра снято).
3. **Эталон путей** `tests/fixtures/business/links.json` — все записи `registry.yaml → links` и `registry.yaml → patches[].links` в виде `[{entity, path, to, source}]`, где `entity` — полный ID раздела, `source` — `links` или `patches`. `to` развёрнут из `@any_object`, `@owner`, `@actor` через `target_sets` в псевдонимы объектов, а они и одиночные псевдонимы в `to` — через `objects` (`metric` → `seaf.company.business.metrics.metric`) в ID разделов без последнего сегмента, а записи с `entity: "*"` (общий блок `provenance`) — в каждую из 23 сущностей. Генерирует тот же скрипт (режим `--registry <путь>`), а не рука.
4. **Интеграционный тест** `tests/test_integration_business.py` под `SEAF_BIZ_IT_URL`, по образцу `test_integration_portal.py`:
   - в `seaf.company.business.changes` не меньше 4 объектов;
   - `get_entity("demo.change.smb_monthly")` находит объект в разделе `seaf.company.business.changes`;
   - POST `/jsonata` с `{"query": "($params.x)", "params": {"x": "ok"}}` возвращает `"ok"`. Запрос идёт прямо через REST-клиент: `run_jsonata` и `seaf_jsonata_query` `params` не принимают.
5. **Контрольный стенд без модуля** (порт `127.0.0.1:18091`): тот же образ и коммит `seaf-metamodel`, но в отдельной копии отключены `seaf-company-business` в `_metamodel_/packages.yaml` и демо `architecture/business_demo/`, а вместо данных примера подключён небольшой манифест `tests/fixtures/nobiz/manifest/` с объектами `example.*`: системы с `integrations`, компоненты, продукты, процессы, цели, люди; один ID лежит в двух разделах. Инструкция — в `tests/fixtures/nobiz/README.md`. Проверить, что портал поднимается без пакета, и записать это в отчёт.
6. **Эталон без модуля** `tests/fixtures/nobiz/baseline.json` — `[{tool, arguments, response}]` для существующих tools: `list_sections`, `describe_section`, `inspect_sections`, `get_entity` (в том числе ID в двух разделах), `find_entities`, `get_relations`, `list_entities`, `find_relation_paths`. Снимается с контрольного стенда кодом `src/` на коммите `e6e1498`, до любых правок M02–M09, скриптом `tests/fixtures/nobiz/capture.py`.
7. **Регрессионный тест** `tests/test_regression_no_business.py` под `SEAF_NOBIZ_IT_URL`: повторяет вызовы из эталона и сравнивает разобранный JSON. Допустимые различия — явный список `(tool, путь поля)` в самом тесте, сначала пустой; всё остальное — ошибка.

Не входит:

- изменения в `src/`;
- проверки новых tools — их добавляют M02–M08.

## Файлы

```
tests/fixtures/business/README.md
tests/fixtures/business/snapshot.py
tests/fixtures/business/manifest_schema.json
tests/fixtures/business/objects.json
tests/fixtures/business/entities.json
tests/fixtures/business/problems.json
tests/fixtures/business/versions.json
tests/fixtures/business/links.json
tests/test_integration_business.py
tests/fixtures/business/targets_index.json
tests/fixtures/business/incoming.json
tests/fixtures/nobiz/README.md
tests/fixtures/nobiz/manifest/…
tests/fixtures/nobiz/capture.py
tests/fixtures/nobiz/baseline.json
tests/test_regression_no_business.py
```

## Критерии приёмки

1. Фикстуры лежат в репозитории, суммарно не больше ~1 MB; в них только ID `demo.*`, `example.*` и служебные ID метамодели.
2. `links.json` покрывает каждую запись `registry.yaml → links` (сейчас 128) и `patches[].links` (сейчас 6); вместе это 134 пути из §13 спецификации. После развёртки `entity: "*"` пар `(entity, path)` должно быть 200: 125 + 3 × 23 = 194 у модуля и 6 у патчей. Оба числа записаны в отчёт; расхождение с реестром — отклонение.
3. Повторный запуск `snapshot.py` на том же стенде даёт те же файлы. Ключи отсортированы; массивы, порядок которых не имеет смысла (`targets_index`, `incoming`, `problems`, `links`), отсортированы по ID; порядок массивов внутри объектов и схемы сохраняется как на портале.
4. Интеграционный тест проходит на стенде и пропускается без `SEAF_BIZ_IT_URL`.
5. Полный `pytest` без переменных окружения зелёный.
6. Регрессионный тест на контрольном стенде зелёный при пустом списке различий и падает, если в эталоне изменить одно значение.

## Проверка

```bash
python tests/fixtures/business/snapshot.py http://127.0.0.1:18090 --registry <seaf-metamodel>/docs/business-module/registry.yaml
.venv/bin/pytest tests/test_integration_business.py                      # skipped
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
SEAF_NOBIZ_IT_URL=http://127.0.0.1:18091 .venv/bin/pytest tests/test_regression_no_business.py
.venv/bin/pytest
```

## Отчёт исполнителя

Подняты и проверены два отдельных ArchTool; чужой контейнер не останавливался и не перезапускался. `src/` и исходная копия `seaf-metamodel` не менялись.

- Образ: `seaf/seaf-archtool-core@sha256:fbb51b79e057fb6abd7ce243323ca592edb0554f9228966e060fcc09f5189d87`, `linux/amd64` на arm64.
- Метамодель: `3854ae1fdfde2f3a5beaada942bc4ad99f75342a`; ядро обоих стендов — `2026.36.0`.
- Бизнес-стенд `127.0.0.1:18090`: `archHash` `9a99e00859695d7a27a853c809b419faddae2f56`, 4 демо-изменения; после отдельной готовности валидаторов — все 21 ID и строка группы. Прогрев до готовности около 9 минут.
- Контрольный стенд `127.0.0.1:18091`: `archHash` `3d2f16fdfa349a375962d977d3cd0df8de1c44f9`, 0 бизнес-изменений, 2 системы, один ID в двух разделах; портал поднимается без пакета.
- Реестр: **128 + 6 = 134** исходных записей; **194 + 6 = 200** развёрнутых пар. Схема: 29 разделов и 47 корневых `$defs`. У варианта 48 целей графовых ссылок, 46 из них вне `objects.json`.
- Два снятия бизнес-снимков совпали побайтно, генерация только `links.json` дала тот же файл. Суммарный объём JSON-фикстур — 513 292 байта. Снимок с контрольного портала был отвергнут без создания выходного каталога.
- Эталон: 10 вызовов 8 tools из отдельного worktree `e6e1498`; регрессия зелёная с пустым списком исключений. Изменение одного значения `list_sections` уронило 1 проверку; после возврата эталона снова 10 прошли.
- `pytest` без URL: 332 passed, 40 skipped (в том числе M01). С обоими URL и `SEAF_METAMODEL_PATH`: 345 passed, 36 skipped. Последние пропуски — другие стенды (`SEAF_IT_URL`, `SEAF_CORP_IT_URL`), не относящиеся к M01.

- Независимое ревью Codex и повторная проверка: закреплена контрольная сумма реестра, скрипты проверяют архитектуру до и после чтения; отклоняются также ссылки на отсутствующие объекты и чужие ID, маскирующиеся под пути полей. После правок снимки и эталон побайтно совпали с исходными.
- Отклонение от списка файлов: добавлен `tests/test_m01_fixture_capture.py` с четырьмя офлайн-тестами на замечания ревью. Других отклонений от объёма M01 нет.
