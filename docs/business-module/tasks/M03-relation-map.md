# M03. Карта связей: охват, версии, обход по схеме

| | |
|---|---|
| Статус | не начата |
| Зависит от | M01 |
| Можно параллельно с | M02, M06, M07 |
| Результат | Карта связей модуля совпадает с `registry.yaml → links`; у версионных связей виден номер версии, у связей из строк массивов — ID строки; ложных совпадений при обходе данных нет |

## Прочитать перед началом

- Спецификация модуля `seaf-metamodel/docs/business-module/SPEC.md`: §3.2 (имена ссылочных полей), §3.3 (версионные ссылки), §3.4 (локальные ID), §4.1 и §4.3 (`owner_ref`, `actor_ref`, `any_object_ref`, `scope`), §7 (связи и поля).
- `src/seaf_mcp/seaf_tools.py`: `extract_relations`, `values_at`, `outgoing_links`, `get_relations`, `_group`.
- Фикстуры M01: `manifest_schema.json`, `objects.json`, `links.json`.

## Проблема

На схеме портала текущий `extract_relations` находит все пути реестра, но добавляет около 200 лишних: ссылки внутри `applicability` и `scope` (сегменты, каналы, продукты). По §4.3 это условия применимости, они не регистрируются в `attr2check` и не являются связями графа.

`values_at`, не найдя ключ на текущем уровне, спускается во все значения-словари (так сделано для `systems.integrations.iNNN`). В массивы он при этом не заходит. Поэтому `versions[].delta[].confirmation.confirmed_by` и сейчас не выдаётся за поле `confirmed_by` верхнего уровня, а вот ключ, найденный во вложенном словаре, — выдаётся. Пример: у объекта нет `owner` верхнего уровня (`provenance`), зато есть словарь `next_check: {owner: …}` — текущий код вернёт связь по полю `owner`, хотя это другое поле.

`get_relations` возвращает только ID: версия у пары `{metric_ref, version}` и локальный ID строки (`d01`) теряются.

## Объём

Входит:

1. **Охват.** При обходе `$defs` не заходить во фрагменты из константы `NON_LINK_DEFS = {"seaf.company.def.business.scope"}`. Исключение — по `$ref` фрагмента, а не по имени поля.
2. **Версионные пары.** Если ссылка — свойство `metric_ref|option_ref|plan_ref|calc_ref`, а у объекта, который его содержит, в схеме есть свойство `version`, элемент карты получает `"versioned": true`. Ключи — константа, сверенная с `registry.yaml → version_refs`.
3. **Обход по схеме.** При построении карты для каждого поля запоминать, какие сегменты пути — карты (`patternProperties` или `additionalProperties`-объект). `values_at` спускается «во все значения словаря» только на этих сегментах. Для полей, у которых такой информации нет, поведение прежнее.
4. **`get_relations`.** У исходящей связи по версионной паре — `version`; у связи, найденной в строке массива с полем `id`, — `row` (`d01`, `W3`, `pilot`). Если таких строк на пути несколько, `row` — `id` ближайшей к ссылке (например, `p1` для `versions[].mechanism.paths[].metric_link_refs`); элементы `versions[]` строками не считаются — у них `version`, а не `id`. Для входящих — то же для найденного поля. Группировка по полю и формат групп не меняются; новые поля только добавляются.
5. **`describe_section`** получает тот же `versioned` в `outgoing_relation_fields` / `incoming_relation_fields`.

Не входит:

- поиск путей — M04;
- раскрытие версий в `get_entity` — M05;
- переход на `seaf.ds.objects_links` портала.

## Файлы

```
src/seaf_mcp/seaf_tools.py
tests/test_seaf_tools.py
tests/test_business_relations.py
```

## Критерии приёмки

1. Сравниваются только 23 раздела `seaf.company.business.*`: множество троек `(раздел, поле, цель)` карты из `manifest_schema.json` равно множеству из `links.json` с `source: links`. Для пяти пропатченных разделов: каждая запись `links.json` с `source: patches` есть в карте (их собственные связи ядра в сравнение не входят).
2. Полей с префиксом `applicability.` и путей через `scope` в карте нет.
3. Все пути с `metric_ref|option_ref|plan_ref|calc_ref` из реестра помечены `versioned: true`, остальные — нет.
4. На `objects.json`: связь `demo.target.smb_regions → demo.metric.revenue` имеет `version: 2`; строки дельты `demo.option.smb_monthly.v1` дают `row` вида `d01`.
5. Тест, который падает на коде до задачи и проходит после: объект без `owner` верхнего уровня, но со словарём `next_check: {owner: "demo.role.x"}` не даёт связи по полю `owner`. Отдельно — регрессия: `confirmed_by` только внутри `versions[].delta[].confirmation` не даёт связи по `confirmed_by` верхнего уровня.
6. Тест на `seaf.company.systems.integrations.iNNN.service` по-прежнему находит сервис.
7. Старые тесты зелёные.

## Проверка

```bash
.venv/bin/pytest tests/test_business_relations.py tests/test_seaf_tools.py
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py   # get_relations("demo.metric.revenue")
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено. Число полей модуля в карте до и после._
