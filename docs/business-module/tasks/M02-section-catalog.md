# M02. Каталог разделов из манифеста

| | |
|---|---|
| Статус | не начата |
| Зависит от | M01 |
| Можно параллельно с | M03, M06, M07 |
| Результат | Названия и описания разделов берутся с портала; у разделов есть модуль, у разделов бизнес-модуля — часть I–VI; есть признак подключённого модуля |

## Прочитать перед началом

- [`../README.md`](../README.md) — правила 1 и 5.
- `seaf-metamodel/docs/business-module/registry.yaml`: `parts`, `entities` (поле части).
- `src/seaf_mcp/seaf_tools.py`: `SECTION_DESCRIPTIONS`, `list_sections`, `describe_section`, `relations()` — образец кэша под `_lock`.
- Фикстура `tests/fixtures/business/entities.json` (M01).

## Объём

Входит:

1. Метод `catalog()`: один запрос на сессию — для разделов корня с префиксом `seaf.company.` вернуть `{section, title, description}` из `$lookup($.entities, section)`; результат кэшируется под `_lock`. Если `entities` в манифесте нет или запрос упал — использовать `SECTION_DESCRIPTIONS`, ошибку записать в лог и не показывать агенту.
2. `list_sections` и `describe_section` отдают `title` и `description` из каталога. Существующее поле `description` сохраняет смысл; `title` — новое поле.
3. Поле `module`: у ID из четырёх и более сегментов — третий сегмент, то есть первый после `seaf.company.` (`seaf.company.ba.clients` → `ba`, `seaf.company.business.metrics` → `business`, `seaf.company.app.diagrams.asis` → `app`); у ID из трёх сегментов (`seaf.company.systems`, `seaf.company.services`, `seaf.company.people`…) — `core`. Правило вычисляется, списка модулей в коде нет.
4. Для разделов `seaf.company.business.*` — поле `part` (`"I. Намерение"` … `"VI. Происхождение факта"`) из статической таблицы, построенной по `registry.yaml → parts` и `entities`. Таблица лежит в коде; тест сверяет её с реестром при заданном `SEAF_METAMODEL_PATH`.
5. Метод `has_business_module()` — есть ли в корне манифеста ключи `seaf.company.business.*`. Признак берётся из списка ключей корня, который каталог получает в том же запросе, а не из `entities`: при запасном варианте (нет `entities`, описания из `SECTION_DESCRIPTIONS`) он остаётся верным. Им пользуются M04, M06 и M07. Форма ответа `list_sections` остаётся массивом: признак модуля видно по полю `module: "business"` у разделов.
6. Описания tools `list_sections` и `describe_section` — упомянуть модуль и часть.

Не входит:

- описания внутри справочника — M08;
- поля-связи — M03.

## Файлы

```
src/seaf_mcp/seaf_tools.py
tests/test_seaf_tools.py
tests/test_integration_business.py      (добавить проверку)
```

## Критерии приёмки

1. На фикстуре все 23 раздела модуля получают русское название и часть.
2. Без `entities` в манифесте `list_sections` отвечает как раньше: описания из `SECTION_DESCRIPTIONS`.
3. За сессию каталог запрашивается один раз (тест с подсчётом вызовов `run_query`).
4. `has_business_module()` — `true` на фикстуре, `true` на фикстуре без `entities` (запасной вариант), `false` на манифесте без разделов `seaf.company.business.*`.
5. `module` на примерах: `seaf.company.systems` → `core`, `seaf.company.ba.clients` → `ba`, `seaf.company.business.changes` → `business`, `seaf.company.app.diagrams.asis` → `app`.
6. Старые тесты зелёные.

## Проверка

```bash
.venv/bin/pytest tests/test_seaf_tools.py
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py   # list_sections содержит «Изменения»
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено._
