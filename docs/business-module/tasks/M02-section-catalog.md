# M02. Каталог разделов из манифеста

| | |
|---|---|
| Статус | готова |
| Зависит от | M01 |
| Можно параллельно с | M03 |
| Результат | Названия разделов берутся с портала, при подключённом модуле — и описания; у разделов есть модуль, у разделов бизнес-модуля — часть I–VI; есть признак подключённого модуля |

## Прочитать перед началом

- [`../README.md`](../README.md) — правила 1 и 5.
- `seaf-metamodel/docs/business-module/registry.yaml`: `parts`, `entities` (поле части).
- `src/seaf_mcp/seaf_tools.py`: `SECTION_DESCRIPTIONS`, `list_sections`, `describe_section`, `relations()` — образец кэша под `_lock`.
- Фикстура `tests/fixtures/business/entities.json` (M01).

## Объём

Входит:

1. Метод `catalog()`: один запрос на сессию — для разделов корня с префиксом `seaf.company.` вернуть `{section, title, description}` из `$lookup($.entities, section)`; и список ключей корня; результат кэшируется под `_lock`. Два случая различаются:
   - ключи прочитаны, а `entities` нет или у части разделов пусты `title` / `description` — для этих разделов берётся `SECTION_DESCRIPTIONS`, результат кэшируется;
   - запрос упал — `list_sections` и `describe_section` отвечают с `SECTION_DESCRIPTIONS`, ошибка пишется в лог, результат **не кэшируется**: следующий вызов повторяет запрос. В HTTP-режиме `SeafTools` живёт весь срок процесса, и закэшированный сбой остался бы навсегда.
2. `list_sections` и `describe_section` отдают `title` из каталога (новое поле). `description` берётся из каталога, только если модуль подключён; без модуля оно прежнее, из `SECTION_DESCRIPTIONS` (правило 1 README: тексты портала от этих строк отличаются).
3. Поле `module`: у ID из четырёх и более сегментов — третий сегмент, то есть первый после `seaf.company.` (`seaf.company.ba.clients` → `ba`, `seaf.company.business.metrics` → `business`, `seaf.company.app.diagrams.asis` → `app`); у ID из трёх сегментов (`seaf.company.systems`, `seaf.company.services`, `seaf.company.people`…) — `core`. Правило вычисляется, списка модулей в коде нет.
4. Для разделов `seaf.company.business.*` — поле `part` (`"I. Намерение"` … `"VI. Происхождение факта"`) из статической таблицы, построенной по `registry.yaml → parts` и `entities`. Таблица лежит в коде; тест сверяет её с реестром при заданном `SEAF_METAMODEL_PATH`.
5. Метод `has_business_module()` — есть ли в корне манифеста ключи `seaf.company.business.*`. Признак берётся из списка ключей корня, который каталог получает в том же запросе, а не из `entities`: при запасном варианте (нет `entities`, описания из `SECTION_DESCRIPTIONS`) он остаётся верным. Если каталог прочитать не удалось, метод пробрасывает ошибку портала, а не возвращает `false`. Им пользуются M04, M06 и M07. Форма ответа `list_sections` остаётся массивом: признак модуля видно по полю `module: "business"` у разделов.
6. Описания tools `list_sections` и `describe_section` — упомянуть модуль и часть.

Не входит:

- описания внутри справочника — M08;
- поля-связи — M03.

## Файлы

```
src/seaf_mcp/seaf_tools.py
tests/test_seaf_tools.py
tests/test_inspect_sections.py          (мок портала не знает запроса каталога)
tests/test_regression_no_business.py    (новые поля — в список допустимых различий)
tests/test_integration_business.py      (добавить проверку)
```

## Критерии приёмки

1. На фикстуре все 23 раздела модуля получают русское название и часть.
2. Без модуля, а также без `entities` в манифесте описания — из `SECTION_DESCRIPTIONS`, даже если портал отдаёт другие. При частично заполненных `entities` запасное описание получают только разделы без него.
3. После успешного ответа каталог больше не запрашивается (тест с подсчётом вызовов `run_query`). После сбоя следующий вызов повторяет запрос и получает верные `title` и `has_business_module()`.
4. `has_business_module()` — `true` на фикстуре, `true` на фикстуре без `entities` (запасной вариант), `false` на манифесте без разделов `seaf.company.business.*`, ошибка при сбое запроса.
5. `module` на примерах: `seaf.company.systems` → `core`, `seaf.company.ba.clients` → `ba`, `seaf.company.business.changes` → `business`, `seaf.company.app.diagrams.asis` → `app`.
6. Старые тесты зелёные.

## Проверка

```bash
.venv/bin/pytest tests/test_seaf_tools.py tests/test_inspect_sections.py
SEAF_METAMODEL_PATH=<seaf-metamodel> .venv/bin/pytest tests/test_seaf_tools.py   # сверка частей с реестром
SEAF_NOBIZ_IT_URL=http://127.0.0.1:18091 .venv/bin/pytest tests/test_regression_no_business.py
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py   # list_sections содержит «Изменения»
```

## Отчёт исполнителя

Каталог за один запрос читает ключи корня и метаданные `$.entities`; успешный ответ кэшируется под `_lock`. Счётчики объектов читаются отдельно и не кэшируются. `has_business_module()` проверяет ключи корня и пробрасывает ошибку запроса. На портале без модуля описания остались прежними. Если в каталоге нет названия, возвращается ID раздела; если нет описания — строка из `SECTION_DESCRIPTIONS` или пустая строка для отсутствующего в словаре раздела. Ошибка каталога логируется, запасной ответ не кэшируется.

- На фикстуре и бизнес-стенде найдены все 23 раздела; для «Изменений» подтверждена часть «V. Изменение». Таблица шести частей сверена с `registry.yaml` метамодели `3854ae1`.
- На контрольном стенде прошли все 10 сравнений с эталоном. Разрешены только `title` и `module` в `list_sections`, `describe_section` и `inspect_sections`.
- Независимое ревью Codex выявило повторные таймауты каталога внутри одного `inspect_sections`. Исправлено: один результат запроса на весь вызов, включая запасной вариант; следующий вызов повторяет запрос. Добавлен тест, повторное ревью замечаний не выявило.
- Полный прогон с обоими стендами M01 и `SEAF_METAMODEL_PATH`: **354 passed, 36 skipped**. Пропуски относятся к другим стендам (`SEAF_IT_URL`, `SEAF_CORP_IT_URL`), не требующимся в M02.

Отклонений от объёма и списка файлов нет; версия не менялась.
