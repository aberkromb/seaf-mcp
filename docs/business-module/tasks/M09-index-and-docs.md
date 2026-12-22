# M09. Индекс метамодели и документация

| | |
|---|---|
| Статус | не начата |
| Зависит от | M04, M05, M06, M07 |
| Можно параллельно с | M08 |
| Результат | Индекс примеров по `SEAF_METAMODEL_PATH` не содержит фикстур и гигантских выражений модуля; README, USAGE и INSTALL описывают новые tools и API ArchTool 2026.36.0 |

## Прочитать перед началом

- `src/seaf_mcp/metamodel_index.py`, `tests/test_metamodel_index.py`.
- `seaf-metamodel/_metamodel_/seaf-company-business/validations/` — валидаторы и `fixtures/`.
- `README.md`, `USAGE.md`, `INSTALL.md` этого репозитория.
- [`../README.md`](../README.md) — «Факты стенда».

## Объём

Входит:

1. **Индекс.**
   - Исключить каталоги `validations/fixtures/` (сценарии ошибок — плохой образец для агента). Сейчас они и так дают 0 записей: это защита на будущее, а не исправление.
   - Замерить на `seaf-metamodel`: сколько записей даёт модуль и сколько из них — выражения валидаторов. Выражения длиннее 5 000 символов **из `seaf-company-business`** исключить из индекса. Понижение в ранге не рассматривать: `search_cookbook` сортирует сам, порядок индекса на него не влияет. На остальные пакеты правило не распространять. Замер ревью: 1 426 записей, из них 241 из модуля и 23 из его `validations/`; длинных выражений 45, из них в модуле 4 — все это представления, не валидаторы. Общий предел `max_expression_chars` (10 000) не менять.
   - `__dev__` по-прежнему исключён: вопросы модели приходят из M07, а не из индекса.
2. **README.** Таблица tools: `list_problems` (M06), `answer_business_question` (M07), новые параметры `get_entity(version)` (M05) и `find_relation_paths(max_steps, include_generic, all_lengths)` (M04). Описывать по фактическому коду этих задач, а не по их текстам. Раздел «Особенности SEAF API»: проверено на 2026.36.0 — прямой POST принимает `params` (tool `seaf_jsonata_query` — нет), доступен `$parsesource`, прогрев с бизнес-модулем ~9 минут. Интеграционные тесты: `SEAF_BIZ_IT_URL`, `SEAF_NOBIZ_IT_URL`.
3. **USAGE.** Сценарий «вопросы об изменении», «трасса системы к цели на дату» (`answer_business_question(14)`) и «маршрут JOIN между разделами» (`find_relation_paths`).
4. **INSTALL.** Ссылка на инструкцию стенда из `tests/fixtures/business/README.md`.
5. Тест: каждый tool из `SeafTools.definitions()` упомянут в README.

Не входит:

- подъём версии — M10.

## Файлы

```
src/seaf_mcp/metamodel_index.py
tests/test_metamodel_index.py
tests/test_tool_descriptions.py     (проверка README)
README.md
USAGE.md
INSTALL.md
```

## Критерии приёмки

1. Тест индекса на временной структуре каталогов модуля: фикстуры исключены, правило для длинных выражений действует на модуль и не затрагивает другие пакеты.
2. На реальном `seaf-metamodel` число записей и время построения индекса записаны в отчёт.
3. README перечисляет все tools; утверждения «POST не поддерживает `params`» нигде не осталось.

## Проверка

```bash
.venv/bin/pytest tests/test_metamodel_index.py tests/test_tool_descriptions.py
SEAF_METAMODEL_PATH=<seaf-metamodel> .venv/bin/pytest tests/test_metamodel_index.py
grep -rn 'не поддерживает `params`' README.md USAGE.md INSTALL.md src/   # пусто
```

## Отчёт исполнителя

_Что сделано, отклонения, как проверено, что не проверено. Замер индекса._
