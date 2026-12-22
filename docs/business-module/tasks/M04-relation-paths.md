# M04. Маршруты между разделами для длинных JOIN

| | |
|---|---|
| Статус | готова |
| Зависит от | M02, M03 |
| Можно параллельно с | M05, M06, M07 |
| Результат | `find_relation_paths` находит маршрут между разделами «система → … → цель» длиной 6 переходов и не предлагает маршрутов через поля-«хабы» |

## Прочитать перед началом

- Спецификация модуля: §4.1 (`any_object_ref` — 25 целей), §4.4 (`provenance`: `owner`, `confirmed_by`, `investigator` у всех 23 сущностей), §12 (вопрос 14: система → возможность продукта → способность → стадия → показатель → целевое значение → цель; 7 разделов, 6 переходов).
- `src/seaf_mcp/relation_paths.py`, `tests/test_relation_paths.py`, `SeafTools.find_relation_paths`.
- Карта связей после M03, `has_business_module()` из M02.
- [`../README.md`](../README.md) — «Факты стенда» (расчёт путей по графу реестра), правило 1.

## Проблема

Эта задача — о маршруте **по схеме**: через какие разделы и поля строить JOIN. Трасса вопроса 14 на дату — другое: она идёт по объектам, проходит несколько версий показателей внутри одного раздела через `metric_links`, пересекает даты и охват. Её даёт `answer_business_question(14)` (M07); `find_relation_paths` её не заменяет.

Хабы двух видов соединяют почти любые два раздела за 2–3 перехода:

- **поля с десятками целей** — `assumptions.about_refs`, `evidences.subject.object_ref`, `options.versions.delta.object_ref`, `options.versions.delta.ka.object_ref` (по 25 целей);
- **поля, которые есть почти у каждого раздела**, — `owner`, `confirmed_by`, `investigator` блока `provenance` (у 23 разделов модуля, `owner` — ещё у пяти пропатченных). Целей у них всего две (роли и люди), но через эти разделы маршрут `systems → product_capabilities → roles ← goals.owner` занимает 3 перехода.

`find_paths` — BFS, который возвращает только кратчайшие маршруты. По графу реестра даже после отсева обоих видов хабов кратчайший маршрут `systems → change.goals` — 4 перехода через `metrics.observed_on_refs` (возможность продукта — одна из целей этого поля). Поэтому маршрут по разделам вопроса 14 (6 переходов) не появится ни при каком отсеве полей: нужен перебор маршрутов длиннее кратчайшего. Кроме того, `MAX_STEPS = 5`.

## Объём

Входит:

1. Параметр `max_steps`: по умолчанию 5, допустимо 1–8; вне диапазона — ошибка с подсказкой.
2. **Хаб-поля.** Вычисляются по карте, а не задаются вручную:
   - поле, у которого ≥ `GENERIC_FIELD_MIN_TARGETS` (константа, 10) целевых разделов;
   - путь поля, который встречается у ≥ `HUB_FIELD_MIN_SECTIONS` (константа, 10) разделов-источников (на графе реестра — `owner`, `confirmed_by`, `investigator`). На полной схеме портала порог проходит и `is_part_of` (15 разделов). Поля, которые в каждом разделе ссылаются только на сам этот раздел, хабами не считаются: в маршрутах они не участвуют, а `excluded_generic_fields` засоряют.
   Если `has_business_module()` истинно, хаб-поля по умолчанию не участвуют в поиске. Без модуля поведение прежнее (правило 1 README): отсев не применяется, ответ совпадает с текущим. Параметр `include_generic: true` возвращает хаб-поля.
3. **Маршруты любой длины.** Параметр `all_lengths` (по умолчанию `false` — прежний BFS по кратчайшим маршрутам). При `true` перебираются простые маршруты (раздел не повторяется) длиной до `max_steps`; в ответ попадают до `MAX_PATHS` маршрутов по возрастанию длины. `via_sections` — список разрешённых промежуточных разделов, а не обязательная последовательность. `MAX_PATHS` и `MAX_EXPANSIONS` действуют и здесь; при срабатывании любого — `truncated: true`, в том числе когда не найдено ни одного маршрута: сейчас ветка пустого результата в `SeafTools.find_relation_paths` этот флаг теряет.
4. В ответе — `excluded_generic_fields: [{section, field, targets, reason}]`, где `reason` — `targets` или `sections`, если что-то отсеяно. При пустом результате подсказка предлагает `include_generic`, `all_lengths` или больший `max_steps`; при результате только из коротких маршрутов — `all_lengths` и `via_sections`.
5. В шаге маршрута — `versioned: true` для версионных пар (из карты M03).
6. Описание tool и схема аргументов — новые параметры; в описании — пример маршрута с `via_sections` и `all_lengths`. Прямо указать, что для длинного маршрута нужны оба: на полной схеме без `via_sections` первым срабатывает `MAX_PATHS` — 10 маршрутов по 3 перехода (замер: около 3 900 рассмотренных рёбер), до длинных перебор не доходит, ответ — с `truncated: true`. Описание называет результат маршрутом для JOIN и отправляет за трассой на дату в `answer_business_question(14)`.

Не входит:

- исполнение JOIN по найденному пути;
- изменение поведения по умолчанию на портале без модуля;
- изменение лимита маршрутов `MAX_PATHS`.

## Файлы

```
src/seaf_mcp/relation_paths.py
src/seaf_mcp/seaf_tools.py          (find_relation_paths, схема аргументов, описание)
tests/test_relation_paths.py
tests/test_business_relations.py
tests/test_regression_no_business.py    (новые поля — в список допустимых различий)
```

## Критерии приёмки

1. На карте из `manifest_schema.json`: `find_relation_paths(seaf.company.systems → seaf.company.change.goals, via_sections=[seaf.company.business.product_capabilities, seaf.company.business.capabilities, seaf.company.business.value_stages, seaf.company.business.metrics, seaf.company.business.targets], max_steps=8, all_lengths=true)` содержит маршрут `product_capabilities.realized_by.system_ref (in) → capabilities.realized_by.product_capability_refs (in) → value_stages.enabled_by_refs (in) → metrics.observed_on_refs (in) → targets.measured_by.metric_ref (in) → targets.goal_ref (out)`. На полной схеме с этим `via_sections` маршрутов ровно три (4, 5 и 6 переходов); число на фикстуре записать в отчёт.
2. При подключённом модуле без `include_generic` в маршрутах нет полей `about_refs`, `subject.object_ref`, `versions.delta.object_ref`, `versions.delta.ka.object_ref`, `owner`, `confirmed_by`, `investigator`. Поля `subject.assumption_ref`, `subject.metric_link_ref`, `subject.delta.option_ref`, `subject.combination.option_ref` (по одной цели) не отсеиваются.
3. С `include_generic: true` и `all_lengths: false` маршруты те же, что у прежнего `find_paths` на **той же** карте после M03 (тест). Со старой картой не сравнивать: M03 убрала из неё охват.
4. На карте без разделов `seaf.company.business.*` ответ без новых параметров совпадает с прежним (тест-эталон).
5. При `max_steps=8, all_lengths=true` срабатывают оба лимита — `MAX_PATHS` и `MAX_EXPANSIONS` (два отдельных теста). Если перебор прерван до первого маршрута, в ответе `paths: []` и `truncated: true`.
6. `is_part_of` нет в `excluded_generic_fields`, даже если поле есть у ≥ `HUB_FIELD_MIN_SECTIONS` разделов (unit-тест на синтетической карте).
7. Старые тесты путей зелёные.

## Проверка

```bash
.venv/bin/pytest tests/test_relation_paths.py tests/test_business_relations.py
SEAF_NOBIZ_IT_URL=http://127.0.0.1:18091 .venv/bin/pytest tests/test_regression_no_business.py
```

## Отчёт исполнителя

- `find_relation_paths` сохраняет поиск кратчайших маршрутов по умолчанию, а с `all_lengths` возвращает простые маршруты в порядке длины. Добавлены `max_steps` (1–8, по умолчанию 5), `include_generic`, `versioned` в шагах и `truncated` при исчерпании лимита, даже если маршруты не найдены. Результат описывает JOIN по схеме, не трассу по объектам на дату.
- С бизнес-модулем хабы вычисляются по карте M03 и отсекаются в обоих направлениях. `targets` в отчёте `excluded_generic_fields` — число различных разделов-целей. На фикстуре:
  - `reason: targets` — `assumptions.about_refs`, `evidences.subject.object_ref`, `options.versions.delta.object_ref` и `options.versions.delta.ka.object_ref` (у каждого 25 целей).
  - `reason: sections` — `owner` (28 разделов), `confirmed_by` и `investigator` (по 23). На полной схеме `owner` встречается у 30 разделов. `is_part_of` там есть у 15 разделов, но все его связи ведут в собственный раздел, поэтому поле не попало в отчёт.
- Критерий 1: и на фикстуре, и через MCP на бизнес-стенде получены ровно **три** маршрута: на 4, 5 и 6 переходов, без усечения. Версионный шаг — `targets.measured_by.metric_ref`. Без `via_sections` на полной схеме получено 10 трёхшаговых маршрутов (`truncated: true`); до `MAX_PATHS` рассмотрено 3 869 рёбер.
- Независимое ревью Codex: проверка имён разделов перенесена перед загрузкой каталога; целочисленные JSON-числа вроде `6.0` принимаются; если короткий маршрут ровно на текущем пределе, подсказка предлагает увеличить `max_steps`. Повторное ревью подтвердило все исправления без новых замечаний. Исправления покрыты тестами; через MCP также проверены ответы с подсказкой для `max_steps=0` и `9`.
- Проверки: 46 целевых тестов и 11 тестов контрольного портала без модуля прошли. Полный прогон с обоими стендами M01 и `SEAF_METAMODEL_PATH`: 395 прошли, 36 пропущены (не заданы URL двух внешних стендов, `SEAF_IT_URL` и `SEAF_CORP_IT_URL`). Дополнительно сверены 1 482 пары разделов на одной карте M03: состав и порядок кратчайших маршрутов без отсева совпали с прежним BFS. Отклонений по объёму задачи нет.
