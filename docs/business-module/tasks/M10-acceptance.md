# M10. Приёмка

| | |
|---|---|
| Статус | готова |
| Зависит от | M01–M09 |
| Можно параллельно с | — |
| Результат | Ветка `business-module` проверена целиком, версия 0.2.0, собрана сводка отклонений; ветка готова к PR |

## Прочитать перед началом

- [`../README.md`](../README.md) — все правила, раздел «Как проверять».
- Отчёты исполнителей M01–M09.
- Спецификация модуля, §12 — ожидаемые ответы на демо.

## Объём

Входит:

1. Полный unit-прогон, прогон с `SEAF_METAMODEL_PATH`.
2. Интеграция на стенде с модулем (`SEAF_BIZ_IT_URL`).
3. Регрессия на контрольном стенде без модуля (`SEAF_NOBIZ_IT_URL`, M01): ответы существующих tools совпадают с эталоном от `e6e1498`, кроме списка допустимых различий; каждое различие из списка объяснено задачей и правилом 1. Дописать в тот же тест новые tools: `answer_business_question` возвращает ошибку из правила 1, `list_problems` работает для остальных групп.
4. Смоук по протоколу MCP — детерминированный, через `tests/mcp_smoke.py` на стенде с модулем: заданные вызовы всех новых и изменённых tools. Сейчас скрипт падает только на ошибке протокола; добавить ключ `--expect 'tool=подстрока'` и ненулевой код возврата, если ответ — ошибка tool или подстроки в нём нет.
5. Отдельно — сценарий с агентом (opencode или другой MCP-клиент с моделью): без подсказок отвечает на вопросы 1, 6 и 14 §12 по демо и находит трассу `demo.app_system.billing → demo.goal.smb_regions` на `2027.06.30` через вопрос 14. Записать вызовы tools и ответы, сверить с §12.
6. Проверка правила 2: `grep` по ветке на внутренние имена и адреса — пусто.
7. Подъём версии 0.1.0 → 0.2.0 в `src/seaf_mcp/__init__.py` и `pyproject.toml`; в `README.md` номера сейчас нет — добавить строку с версией 0.2.0 (правило 5).
8. Сводка отклонений из отчётов M01–M09 и перечень непроверенного — в отчёт этой задачи.

Не входит:

- push и PR — по просьбе владельца.

## Файлы

```
src/seaf_mcp/__init__.py
pyproject.toml
README.md
tests/mcp_smoke.py
tests/test_regression_no_business.py
docs/business-module/tasks/M10-acceptance.md
```

## Критерии приёмки

1. Все прогоны из «Проверки» зелёные, и обязательные тесты действительно выполнены, а не пропущены: число passed и skipped по каждой команде — в отчёте. Красный или пропущенный обязательный прогон оставляет задачу в статусе `на проверке` или `заблокирована`, даже если причина записана.
2. Версия 0.2.0 совпадает в трёх местах.
3. Статусы M01–M09 — «готова».
4. Смоук по протоколу завершился с кодом 0. Сценарий с агентом записан: какие tools вызвал, что ответил, совпало ли с §12.

## Проверка

```bash
.venv/bin/pytest
SEAF_METAMODEL_PATH="$(cd ../seaf-metamodel && pwd)" .venv/bin/pytest
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
SEAF_NOBIZ_IT_URL=http://127.0.0.1:18091 .venv/bin/pytest tests/test_regression_no_business.py
grep -H '^| Статус' docs/business-module/tasks/*.md
```

Детерминированный MCP stdio на бизнес-стенде (из корня репозитория, Bash,
`seaf-metamodel` рядом; укажите свой путь при другом расположении):

```bash
API_BASE_URL=http://127.0.0.1:18090 ENDPOINT_CATALOG_PATH="$PWD/endpoints.json" \
MCP_TRANSPORT=stdio REQUEST_TIMEOUT=45 MAX_RESPONSE_CHARS=0 \
SEAF_METAMODEL_PATH="$(cd ../seaf-metamodel && pwd)" PYTHONPATH="$PWD/src" \
.venv/bin/python tests/mcp_smoke.py \
  --call 'list_sections' --expect 'list_sections=seaf.company.business.changes' \
  --call 'describe_section={"section":"seaf.company.business.targets"}' \
  --expect 'describe_section=measured_by.metric_ref' --expect 'describe_section="versioned": true' \
  --call 'inspect_sections={"sections":["seaf.company.business.changes"]}' \
  --expect 'inspect_sections=decisions.chosen.option_ref' \
  --call 'get_entity={"id":"demo.metric.revenue","version":1}' \
  --expect 'get_entity="version_data"' --expect 'get_entity="version": 1' \
  --call 'get_relations={"id":"demo.metric.revenue","direction":"in"}' \
  --expect 'get_relations=demo.target.smb_regions' --expect 'get_relations="version": 2' \
  --call 'find_relation_paths={"start_section":"seaf.company.systems","end_section":"seaf.company.change.goals","max_steps":8,"all_lengths":true,"via_sections":["seaf.company.business.product_capabilities","seaf.company.business.capabilities","seaf.company.business.value_stages","seaf.company.business.metrics","seaf.company.business.targets"]}' \
  --expect 'find_relation_paths=measured_by.metric_ref' --expect 'find_relation_paths="count": 3' \
  --call 'list_problems={"group":"seaf.metamodel.business"}' \
  --expect 'list_problems="present": 21' \
  --call 'answer_business_question={"question":14,"system":"demo.app_system.billing","date":"2027.06.30"}' \
  --expect 'answer_business_question=demo.goal.smb_regions' \
  --call 'metamodel_guide' --expect 'metamodel_guide=Бизнес-модель изменений' \
  --call 'find_jsonata_examples={"queries":["business.latest_metric_versions"],"limit":1}' \
  --expect 'find_jsonata_examples=business.latest_metric_versions' \
  --call 'seaf_jsonata_query={"query":"$count($keys($lookup($, \"seaf.company.business.changes\")))"}' \
  --expect $'seaf_jsonata_query=Response:\n4' \
  -- .venv/bin/python -m seaf_mcp.server
```

## Отчёт исполнителя

### Прогоны

Оба стенда M01 уже работали. Проверены `coreVersion: 2026.36.0` и `archHash`:
`9a99e00859695d7a27a853c809b419faddae2f56` (бизнес),
`3d2f16fdfa349a375962d977d3cd0df8de1c44f9` (контроль). Метамодель — `3854ae1`.

| Команда (`-q -rs` у pytest) | Passed | Skipped |
|---|---:|---:|
| `.venv/bin/pytest` | 568 | 70 |
| `SEAF_METAMODEL_PATH=../seaf-metamodel .venv/bin/pytest` | 572 | 66 |
| `SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py` | 26 | 0 |
| `SEAF_NOBIZ_IT_URL=http://127.0.0.1:18091 .venv/bin/pytest tests/test_regression_no_business.py` | 13 | 0 |
| `.venv/bin/pytest` с обоими URL M01 и `SEAF_METAMODEL_PATH` | 611 | 36 |

Все команды вернули 0. Без URL ожидаемо пропускаются live-тесты; без пути к метамодели — ещё четыре сверки с ней. В совмещённом прогоне пропущены только 36 тестов внешних порталов (`SEAF_IT_URL`, `SEAF_CORP_IT_URL`). Обязательные интеграции и сверки с метамоделью выполнены.

- **Контрольный стенд:** 10 сравнений восьми tools с неизменённым эталоном `e6e1498`. По правилу 1 допустимы только добавления `title` и `module` в каталоге (M02; прежние описания сравниваются без исключений), `versioned` у полей связей (M03) и шагов схемы (M04), `refs` и `ambiguous` в `get_relations` (M03). Единственное изменение прежней семантики — группировка целей по фактическому разделу и фильтрация входящих связей по разделу, включая `target_section` для дублирующегося ID (M03, исключение из правила 1). Остальные поля сравниваются строго. Два новых live-теста подтвердили точную ошибку `answer_business_question` без модуля и совпадение сводки `list_problems` с сырым API для обычной группы и всех групп без бизнес-покрытия.
- **Смоук:** 11 заданных MCP-вызовов, все `--expect` совпали, код 0. Ожидания проверяются до сокращения консольного вывода; ошибки MCP, ошибки SEAF (в том числе частичные) и ответы с текстовым или JSON-маркером серверной обрезки дают ненулевой код. Добавленный `tests/test_mcp_smoke.py` покрывает CLI на MCP stdio без стенда (21 тест).
- **Публичность:** `git grep -inE` по отслеживаемым файлам ветки на известные внутренние имена, домены и локальные пути не дал совпадений; отдельный просмотр списка URL и почтовых адресов выявил только публичные, тестовые и loopback-адреса. `git diff --check` — без замечаний.
- **Версия:** `0.2.0` в `src/seaf_mcp/__init__.py`, `pyproject.toml` и `README.md`; сборка `uv build --wheel` успешна, в `METADATA` wheel также `0.2.0`. M01–M09 — «готова».

### Агентский сценарий и сверка с §12

Отдельный сеанс Codex CLI 0.179.0 с MCP stdio, на том же бизнес-стенде. В запросе не было номеров вопросов из спецификации, ID объектов, названий tools, схемы или ожидаемой трассы. Источник данных для агента — подключённый MCP. Текст запроса:

> 1. Какую цель обслуживает изменение «Помесячная подписка для МСБ» и как от рычага дойти до целевого показателя? Укажи виды и статусы звеньев и что ещё неизвестно. 2. Какие варианты рассмотрены для этого изменения и каковы их статусы? 3. Чему служит система «Биллинг» на 30 июня 2027 года и в каком охвате? Покажи трассу до цели.

Фактические MCP-вызовы и существенные части ответов (в порядке вызовов):

| Tool и аргументы | Ответ MCP |
|---|---|
| `find_entities(text="Помесячная подписка для МСБ")` | Один объект: `demo.change.smb_monthly` в разделе изменений |
| `find_entities(text="Биллинг")` | Три совпадения; агент выбрал `demo.app_system.billing` из `seaf.company.systems` |
| `answer_business_question(question=1, change="demo.change.smb_monthly")` | `demo.goal.smb_regions`, `demo.target.smb_regions`, `demo.metric.revenue` v2; звенья «Гипотеза» и «Определение» со статусами. В `unknown` — `demo.mlink.entry_barrier_conversion` и раздельные вклады двух рычагов |
| `answer_business_question(question=6, change="demo.change.smb_monthly")` | V0–V4 с типами, статусами и основаниями. V0 — «Ничего не делать», V2 — «Без ИТ», V4 — «Отклонён» |
| `answer_business_question(question=14, system="demo.app_system.billing", date="2027.06.30")` | Полный путь до `demo.goal.smb_regions`, доступность с `2027.01.01`, сегмент МСБ и шесть пилотных городов; путь показывает зависимость, не размер вклада |
| `get_entity(id="demo_city_01")` | Отдельный объект не найден; агент оставил коды городов без вымышленных названий |
| `get_entity(id="demo.role.cabinet_product_head")` | «Руководитель продукта личного кабинета» |
| `get_entity(id="demo.role.smb_researcher")` | «Исследователь МСБ» |
| `get_entity(id="demo.obl.fair_search")` | Публичное обещание «Честная выдача» |

Содержание финального ответа агента и сверка:

- **§12, №1:** рост выручки МСБ в регионах на 25% к концу 2027Q4, метрика выручки v2. Снижение первого платежа и самостоятельное оформление → конверсия → новые платящие → плательщики за окно → выручка. Агент различил неизвестную гипотезу «Порог входа → конверсия», допущение для самооформления и подтверждённые связи-определения; назвал исследователя МСБ и оговорил отсутствие раздельных оценок рычагов. Совпало.
- **§12, №6:** V0 — ничего не делать (рассматривается), V1 — помесячная подписка с самооформлением (выбран ограниченный пилот), V2 — рассрочка через менеджера, без ИТ (в резерве), V3 — первый месяц бесплатно (отложен), V4 — повышение позиции независимо от релевантности (отклонён). Совпало.
- **§12, №14:** на `2027.06.30` «Биллинг» обеспечивает ежемесячные списания в шести пилотных городах для МСБ. Агент назвал цепочку своими словами; ID из того же ответа MCP: `demo.app_system.billing` → `demo.pc.subscribe_in_cabinet` → `demo.cap.self_checkout` → `demo.stage.pay` → `demo.metric.conversion` → `demo.metric.new_payers` → `demo.metric.payers` → `demo.metric.revenue` → `demo.target.smb_regions` → `demo.goal.smb_regions`. Уточнил, что способность остаётся допущением, а количественный вклад системы не установлен. Совпало.

OpenCode не завершил сценарий: ошибка авторизации, недоступная модель и один остановленный запуск без ответа. Приёмочный сценарий выполнен через Codex, как допускают условия задачи.

### Сводка отклонений и непроверенного

- **M01:** дополнительно добавлен `tests/test_m01_fixture_capture.py`. **M03:** неполный снимок кандидатов входящих связей дополнен для unit подходящими строками других объектов; `subject.delta` проверен на синтетике и на живом демо. **M06:** дополнительно изменён `tests/test_http_transport.py`; негативную фикстуру R-05 на портал не загружали. **M08:** изменён `seaf_tools.py` вне исходного списка файлов, чтобы бизнес-примеры не вытесняли обычные на портале без модуля; запрос окон — выборка, не эквивалент R-10. **M09:** холодный прогрев не повторяли. В отчётах M02, M04, M05 и M07 отклонения от объёма не указаны.
- **M10:** дополнительно добавлен `tests/test_mcp_smoke.py` с регрессиями CLI. Холодный прогрев, внешние порталы и браузерная отрисовка в эту приёмку не входили. Непроверенных обязательных прогонов нет.
- **Независимое ревью Codex:** исправлены пропущенная частичная ошибка `inspect_sections`, принятие обрезанного ответа (текстовый маркер и специальные JSON-формы `list_problems` и `answer_business_question`) и неполное сравнение нефильтрованной сводки `list_problems` с сырым API. После исправлений повторены смоук и матрица pytest; три негативных вызова на живом MCP (частичная ошибка, текстовая и JSON-обрезка) вернули код 1. Финальное независимое ревью подтвердило исправления, открытых замечаний нет.
