# M05. Версии объектов в `get_entity`

| | |
|---|---|
| Статус | не начата |
| Зависит от | M03 |
| Можно параллельно с | M04 |
| Результат | Версионируемый объект можно получить по одной версии; его версионные ссылки раскрыты с названиями и проверкой существования |

## Прочитать перед началом

- Спецификация модуля: §3.3 (версионируются `metrics`, `options`, `effect_calcs`, `measurement_plans`; ссылка — пара «ID, номер»), §5.5 (`options`).
- `SeafTools.get_entity`, `SeafTools.titles`, `response_formatter.py` (обрезка по `MAX_RESPONSE_CHARS`).
- Фикстура `objects.json` (M01), карта связей с `versioned` (M03).

## Объём

Входит:

1. `get_entity(id, version?)`. Если у объекта есть массив `versions[]` с полем `version`:
   - без `version` — общие поля объекта, `versions_available: [..]`, `latest: N` и одна последняя версия в поле `version_data`;
   - `version: N` — то же с версией N;
   - `version: "all"` — объект целиком, как сейчас;
   - несуществующий номер — `{"error": ..., "versions_available": [..]}`.
   Объекты без `versions[]` отвечают прежней формой; параметр `version` для них игнорируется с примечанием.
2. Поле `version_refs`: версионные пары внутри возвращаемой части объекта — `[{field, ref, version, title, exists}]`, где `exists` — есть ли у цели такая версия. Названия и версии целей — одним запросом к порталу (по образцу `titles()`).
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
```

## Критерии приёмки

1. `get_entity("demo.option.smb_monthly.v1")` по фикстуре укладывается в `MAX_RESPONSE_CHARS` по умолчанию и содержит дельту последней версии. Выбор версии проверяется на `demo.metric.revenue` (версии 1 и 2, единственный объект демо с несколькими версиями): без `version` — `latest: 2` и данные версии 2, с `version: 1` — данные версии 1, данных другой версии в ответе нет.
2. `version: 99` — ошибка со списком доступных версий.
3. `version_refs` у `demo.target.smb_regions` содержит `demo.metric.revenue`, `version: 2`, `exists: true`; пара на несуществующую версию даёт `exists: false`.
4. `version: "all"` и объекты без `versions[]` — ответ совпадает с прежним (тест-эталон).
5. `get_relations("demo.option.smb_monthly.v1")` до и после задачи даёт одинаковый ответ, включая связи по полям `versions.*` (unit-тест).
6. Старые тесты зелёные.

## Проверка

```bash
.venv/bin/pytest tests/test_seaf_tools.py tests/test_business_relations.py
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено. Размер ответа для `demo.option.smb_monthly.v1` до и после._
