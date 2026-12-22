# M01. Стенд, фикстуры, интеграционный тест

| | |
|---|---|
| Статус | не начата |
| Зависит от | — |
| Можно параллельно с | — |
| Результат | Воспроизводимый стенд ArchTool с бизнес-модулем, снимки ответов портала в `tests/fixtures/business/`, каркас `tests/test_integration_business.py` |

Остальные задачи пишут unit-тесты на этих фикстурах и интеграционные проверки — в этот файл.

## Прочитать перед началом

- [`../README.md`](../README.md) — «Факты стенда», правила 2 и 9.
- `seaf-metamodel/README.md`, раздел «Быстрый старт» — запуск ArchTool.
- `seaf-metamodel/_metamodel_/seaf-company-business/__dev__/tools/questions/README.md`, раздел «ArchTool».
- `seaf-metamodel/docs/business-module/registry.yaml`: `entities`, `objects`, `links`, `patches`, `version_refs`, `target_sets`.
- В этом репозитории: `tests/test_integration_portal.py` (образец интеграционного теста), `tests/fixtures/datasets/README.md`, `tests/fixtures/jsonata/README.md` (образец описания фикстур).

## Объём

Входит:

1. **Стенд.** Инструкция в `tests/fixtures/business/README.md`: образ `seaf/seaf-archtool-core:latest`, копия `seaf-metamodel@main`, смонтированная только для чтения, `VUE_APP_DOCHUB_ROOT_MANIFEST` на её `dochub.yaml`, свой порт (по умолчанию `127.0.0.1:18090`). Готовность — `GET /seaf-core/api/core/storage/versions` и непустой `$count($keys($lookup($, "seaf.company.business.changes")))`; прогрев около 9 минут. Если на машине уже работает чужой стенд, его разрешено использовать только на чтение: не останавливать и не перезапускать.
2. **Скрипт снимка** `tests/fixtures/business/snapshot.py` — только запросы чтения, адрес из аргумента. Он сохраняет:
   - `manifest_schema.json` — `$manifestschema()`, суженная до 23 разделов модуля, пяти пропатченных (`seaf.company.change.goals`, `seaf.company.ba.clients`, `ba.products`, `ba.channels`, `ba.processes`), одного раздела с `patternProperties`-картой (`seaf.company.systems`, ради `integrations`) и всех `$defs`, на которые они ссылаются (транзитивно);
   - `objects.json` — `demo.option.smb_monthly.v1`, `demo.plan.smb_monthly.p1`, `demo.evidence.smb_monthly.e1`, `demo.metric.revenue`, `demo.target.smb_regions`, `demo.change.smb_monthly` с указанием раздела;
   - `entities.json` — `{раздел: {title, description}}` из `$.entities` для разделов из схемы;
   - `problems.json` — ответ `GET /seaf-core/api/core/storage/problems/`;
   - `versions.json` — ответ `/versions` (какой версией ядра снято).
3. **Эталон путей** `tests/fixtures/business/links.json` — все записи `registry.yaml → links` и `registry.yaml → patches[].links` в виде `[{entity, path, to, source}]`, где `entity` — полный ID раздела, `source` — `links` или `patches`. `to` развёрнут из `@any_object`, `@owner`, `@actor` через `target_sets` в ID разделов, а записи с `entity: "*"` (общий блок `provenance`) — в каждую из 23 сущностей. Генерирует тот же скрипт (режим `--registry <путь>`), а не рука.
4. **Интеграционный тест** `tests/test_integration_business.py` под `SEAF_BIZ_IT_URL`, по образцу `test_integration_portal.py`:
   - в `seaf.company.business.changes` не меньше 4 объектов;
   - `get_entity("demo.change.smb_monthly")` находит объект в разделе `seaf.company.business.changes`;
   - POST `/jsonata` с `{"query": "($params.x)", "params": {"x": "ok"}}` возвращает `"ok"`.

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
```

## Критерии приёмки

1. Фикстуры лежат в репозитории, суммарно не больше ~1 MB; в них только ID `demo.*` и служебные ID метамодели.
2. `links.json` покрывает каждую запись `registry.yaml → links` (сейчас 128) и `patches[].links` (сейчас 6); вместе это 134 пути из §13 спецификации. После развёртки `entity: "*"` пар `(entity, path)` должно быть 200: 125 + 3 × 23 = 194 у модуля и 6 у патчей. Оба числа записаны в отчёт; расхождение с реестром — отклонение.
3. Повторный запуск `snapshot.py` на том же стенде даёт те же файлы (стабильный порядок ключей).
4. Интеграционный тест проходит на стенде и пропускается без `SEAF_BIZ_IT_URL`.
5. Полный `pytest` без переменных окружения зелёный.

## Проверка

```bash
python tests/fixtures/business/snapshot.py http://127.0.0.1:18090 --registry <seaf-metamodel>/docs/business-module/registry.yaml
.venv/bin/pytest tests/test_integration_business.py                      # skipped
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
.venv/bin/pytest
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено. Версия ядра и хэш архитектуры стенда (`versions.json`)._
