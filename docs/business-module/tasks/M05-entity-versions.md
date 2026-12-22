# M05. Версии объектов в `get_entity`

| | |
|---|---|
| Статус | не начата |
| Зависит от | M03 |
| Можно параллельно с | M04, M06, M07 |
| Результат | Версионируемый объект можно получить по одной версии; его версионные ссылки раскрыты с названиями и проверкой существования |

## Прочитать перед началом

- Спецификация модуля: §3.3 (версионируются `metrics`, `options`, `effect_calcs`, `measurement_plans`; ссылка — пара «ID, номер»), §5.5 (`options`).
- `SeafTools.get_entity`, `SeafTools.titles`, `response_formatter.py` (обрезка по `MAX_RESPONSE_CHARS`).
- Фикстура `objects.json` (M01), карта связей с `versioned` (M03).

## Объём

Входит:

1. `get_entity(id, version?)`. Выбор версии действует только для четырёх разделов: `metrics`, `options`, `effect_calcs`, `measurement_plans` (константа, сверенная с `registry.yaml → entities[].versioned`). Массив `versions[]` в любом другом разделе, в том числе пользовательском, форму ответа не меняет. Для объекта этих разделов:
   - без `version` — `{id, section, entity, versions_available: [..], latest: N, version_data, version_refs}`, где `entity` — поля объекта без `versions`, `latest` — **наибольший номер**, а не последний элемент массива, `version_data` — эта версия;
   - `version: N` — то же с версией N;
   - `version: "all"` — `entity` целиком, как сейчас; из новых полей только `version_refs`;
   - несуществующий номер — `{"error": ..., "versions_available": [..]}`;
   - `versions` пуст или отсутствует — `versions_available: []`, `latest: null`, без `version_data`; запрос номера даёт ошибку.
   Объекты остальных разделов отвечают прежней формой (плюс `version_refs`, если есть пары); переданный `version` игнорируется с `note`. Если ID найден в нескольких разделах, ответ остаётся массивом, и правила применяются к каждому элементу отдельно.
2. Поле `version_refs` рядом с `entity`: версионные пары внутри возвращаемой части объекта — `[{field, ref, version, title, exists}]`. Оно есть у объектов любых разделов, у которых в карте M03 есть поля `versioned`, — например, у `targets`, хотя сами они не версионируются; если пар нет, нет и поля. `exists` — в разделе, который задаёт типовой ключ (`metric_ref` → `metrics` и т. д.), есть объект с таким ID и у него есть такой номер; совпадение ID в другом разделе не считается. Названия и версии целей — одним запросом к порталу (по образцу `titles()`).
3. **`get_relations` работает с полным объектом.** Сейчас он берёт объект через `get_entity`; после п. 1 пути `versions.*` исчезли бы (у `demo.option.smb_monthly.v1` — почти все исходящие связи). Вынести чтение полного объекта во внутренний метод и вызывать его из `get_entity` и `get_relations`.
4. Описание tool и схема аргументов (`version`: integer или `"all"`).

Не входит:

- версии в `list_entities` и `inspect_sections` (там достаточно M03);
- сравнение версий между собой.

## Файлы

```
src/seaf_mcp/seaf_tools.py
tests/test_seaf_tools.py
tests/test_business_relations.py
tests/test_integration_business.py      (добавить проверку)
tests/test_regression_no_business.py    (при необходимости — список допустимых различий)
```

## Критерии приёмки

1. `get_entity("demo.option.smb_monthly.v1")` по фикстуре имеет форму из п. 1 «Объёма» и содержит дельту последней версии. Размер здесь не показатель: ответ и сейчас занимает 22 063 символа, меньше лимита. Выбор версии проверяется на `demo.metric.revenue` (версии 1 и 2, единственный объект демо с несколькими версиями): без `version` — `latest: 2` и данные версии 2, с `version: 1` — данные версии 1, данных другой версии в ответе нет.
2. `version: 99` — ошибка со списком доступных версий. Синтетика: версии в порядке 3, 1, 2 дают `latest: 3`; пустой `versions[]`; ID в двух разделах — массив, где версия выбрана только у элемента версионируемого раздела.
3. `version_refs` у `demo.target.smb_regions` содержит `demo.metric.revenue`, `version: 2`, `exists: true`; пара на несуществующую версию, на отсутствующий объект и на ID, который есть только в другом разделе, даёт `exists: false`.
4. `version: "all"` и объекты неверсионируемых разделов — ответ без поля `version_refs` совпадает с прежним (тест-эталон). Объект чужого раздела с собственным `versions[]` отвечает по-прежнему.
5. `get_relations("demo.option.smb_monthly.v1")` до и после задачи даёт одинаковый ответ, включая связи по полям `versions.*` (unit-тест).
6. Старые тесты зелёные.

## Проверка

```bash
.venv/bin/pytest tests/test_seaf_tools.py tests/test_business_relations.py
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
SEAF_NOBIZ_IT_URL=http://127.0.0.1:18091 .venv/bin/pytest tests/test_regression_no_business.py
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено. Размер ответа для `demo.option.smb_monthly.v1` до и после._
