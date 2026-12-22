# Примеры использования SEAF MCP Server

## Запуск с различными конфигурациями

### Базовый запуск
```bash
docker run -i --rm \
  -e API_BASE_URL=http://localhost:8080 \
  seaf-mcp:latest
```

### Запуск с увеличенным таймаутом
```bash
docker run -i --rm \
  -e API_BASE_URL=http://localhost:8080 \
  -e REQUEST_TIMEOUT=60 \
  seaf-mcp:latest
```

### Запуск с DEBUG логированием
```bash
docker run -i --rm \
  -e API_BASE_URL=http://localhost:8080 \
  -e LOG_LEVEL=DEBUG \
  seaf-mcp:latest
```

### Запуск с кастомным каталогом endpoints
```bash
docker run -i --rm \
  -e API_BASE_URL=http://localhost:8080 \
  -e ENDPOINT_CATALOG_PATH=/custom/endpoints.json \
  -v /path/to/custom/endpoints.json:/custom/endpoints.json:ro \
  seaf-mcp:latest
```

## Примеры вызовов через MCP tools

### 1. Проверка здоровья сервера
**Tool:** `get_health`

```json
{
  "name": "get_health",
  "arguments": {}
}
```

**Ожидаемый ответ:**
```
Request:
GET /health

Status:
200

Response:
{
  "message": "app is alive"
}
```

### 2. Получение версий манифеста
**Tool:** `get_seaf_core_api_core_storage_versions`

```json
{
  "name": "get_seaf_core_api_core_storage_versions",
  "arguments": {}
}
```

**Ожидаемый ответ:**
```
Request:
GET /seaf-core/api/core/storage/versions

Status:
200

Response:
{
  "archHash": "...",
  "coreVersion": "2026.36.0",
  "enableChecker": true
}
```

### 3. Выполнение JSONata запроса
**Tool:** `seaf_jsonata_query`

Для выполнения произвольных выражений в MCP используйте `seaf_jsonata_query` (POST).

```json
{
  "name": "seaf_jsonata_query",
  "arguments": {
    "query": "$count($keys(`seaf.company.systems`))"
  }
}
```

**Ожидаемый ответ:**
```
Request:
POST /seaf-core/api/core/storage/jsonata

Status:
200

Response:
878
```

### 4. Поиск по названию
**Tool:** `find_entities`. Пример для портала с моделью Hotel Booking.

```json
{
  "name": "find_entities",
  "arguments": {
    "section": "seaf.company.systems",
    "text": "бронирование"
  }
}
```

**Ожидаемый ответ:** `total` и `items` с `section`, `id`, `title` для совпадений.
Используйте найденный `id` в `get_entity` или `get_relations`.

### 5. Описание результата JSONata-запроса
**Tool:** `describe_query_result`

```json
{
  "name": "describe_query_result",
  "arguments": {
    "query": "$.\"seaf.company.people\""
  }
}
```

**Ожидаемый ответ:** `result_type` (array/object/scalar/missing), `count` по всему
результату, `fields` с покрытием `present_in k/n`, `top_keys` и до 3 `examples`
(каждый ≤1500 символов). Схема строится по первым 100 элементам — это разведка
перед `seaf_jsonata_query`, а не полная схема. Пустой результат — `missing` с
явным пояснением; терминальные агрегаты (`$count` и т. п.) — скаляр в `value`.

### 6. JSONata поверх датасета
**Tool:** `query_dataset`

```json
{
  "name": "query_dataset",
  "arguments": {
    "origin": "seaf.company.ds.people",
    "source": "$keys($)[[0..2]]"
  }
}
```

`origin` — ID датасета (корневой `$` — сам датасет) или объект `{алиас: dataset_id}`
(тогда `$` — мапа, датасет доступен как `$."алиас"`). В отличие от `seaf_jsonata_query`,
корневой `$` здесь — данные датасета, а не манифест. `source` оборачивается в `(...)` автоматически.
Доступны любые датасеты, включая служебные `seaf.ds.*` — сужайте выборку: ответ считается на портале целиком.

### 7. Просмотр нескольких разделов
**Tool:** `inspect_sections`

```json
{
  "name": "inspect_sections",
  "arguments": {
    "sections": ["seaf.company.systems", "seaf.company.services"],
    "sample_limit": 2
  }
}
```

**Ожидаемый ответ:** по каждому разделу `count`, `attributes` с частотой,
исходящие/входящие поля-связи и до `sample_limit` (1-3, по умолчанию 2) образцов.
Образцы ограничены по размеру (длинные строки/массивы/карты сокращаются с пометкой);
раздел целиком не выгружается. Порядок: `list_sections` → `inspect_sections` → запрос.

### 8. Чтение именованного датасета
**Tool:** `get_dataset`

```json
{
  "name": "get_dataset",
  "arguments": {
    "dataset_id": "seaf.company.ds.people"
  }
}
```

**Ожидаемый ответ:** объект объектов (ключ — ID записи), поля записи:
`title` (ФИО), `role`, `department` и технические `__id__`/`__entity_id__`/`__object_id__`/`__link_to_card__`.

Доступны только датасеты `seaf.company.ds.*`; служебные (`seaf.ds.*`, `seaf.toolkit.ds.*`)
отклоняются до запроса (десятки МБ). Неизвестный ID — сообщение об ошибке
(портал отвечает HTTP 200 с `null`).

### 9. Вопросы об изменении
**Tool:** `answer_business_question` на портале с бизнес-модулем.

Найдите ID в `seaf.company.business.changes` через `find_entities` или
`list_entities`. Затем запросите конкретный вопрос (номер 1–13) либо весь блок
по изменению (`"all"`). Например, вопрос 1 на демо:

```json
{
  "name": "answer_business_question",
  "arguments": {"question": 1, "change": "demo.change.smb_monthly"}
}
```

В ответе `question`, `title`, `answer` и `unknown`: неизвестное не следует
додумывать. Для `"all"` возвращается массив; вопрос 14 будет пропущен, если не
переданы оба параметра `system` и `date`. Если есть `omitted`, вызовите
нужный вопрос отдельно. Для проверки отдельных объектов откройте их через
`get_entity`; для версионного объекта можно передать номер, например
`{"id": "demo.metric.revenue", "version": 2}`.

### 10. Трасса системы к цели на дату
**Tool:** `answer_business_question`, вопрос 14.

```json
{
  "name": "answer_business_question",
  "arguments": {
    "question": 14,
    "system": "demo.app_system.billing",
    "date": "2027.06.30"
  }
}
```

На демо среди результатов есть трасса к `demo.goal.smb_regions`: это связи
**конкретных объектов** с учётом даты и охвата. Если путей нет, `paths: []` для
известной системы — допустимый ответ. `change` для вопроса 14 не требуется.

### 11. Маршрут JOIN между разделами
**Tool:** `find_relation_paths`.

Если нужно написать свой JOIN, найдите допустимые по схеме переходы. Например,
от систем к целям через разделы бизнес-модуля:

```json
{
  "name": "find_relation_paths",
  "arguments": {
    "start_section": "seaf.company.systems",
    "end_section": "seaf.company.change.goals",
    "via_sections": [
      "seaf.company.business.product_capabilities",
      "seaf.company.business.capabilities",
      "seaf.company.business.value_stages",
      "seaf.company.business.metrics",
      "seaf.company.business.targets"
    ],
    "max_steps": 8,
    "all_lengths": true
  }
}
```

`via_sections` — список разрешённых промежуточных разделов, а не порядок обхода.
В шагах смотрите `field`, `direction` (`in`/`out`) и `versioned: true` для
версионных пар. Если нужны отсеянные по умолчанию хаб-поля, добавьте
`include_generic: true`; если ответ `truncated: true`, сузьте `via_sections`.
Возвращаются маршруты **между разделами**, без чтения экземпляров и выполнения
JOIN. Для написания запроса найдите пример из группы `relations` через
`find_jsonata_examples`. Для готовой трассы объектов воспользуйтесь вопросом 14.

## Конфигурация для OpenCode

### Для локального SEAF API
```json
{
  "mcpServers": {
    "seaf": {
      "command": "docker",
      "args": [
        "run",
        "-i",
        "--rm",
        "-e", "API_BASE_URL=http://host.docker.internal:8080",
        "seaf-mcp:latest"
      ]
    }
  }
}
```

### Для удаленного SEAF API
```json
{
  "mcpServers": {
    "seaf-prod": {
      "command": "docker",
      "args": [
        "run",
        "-i",
        "--rm",
        "-e", "API_BASE_URL=https://seaf-portal.example.com",
        "-e", "REQUEST_TIMEOUT=60",
        "seaf-mcp:latest"
      ]
    }
  }
}
```

### С DEBUG логами
```json
{
  "mcpServers": {
    "seaf-debug": {
      "command": "docker",
      "args": [
        "run",
        "-i",
        "--rm",
        "-e", "API_BASE_URL=http://localhost:8080",
        "-e", "LOG_LEVEL=DEBUG",
        "seaf-mcp:latest"
      ]
    }
  }
}
```

## Локальная разработка (без Docker)

### Установка зависимостей
```bash
pip install -r requirements.txt
```

### Запуск сервера
```bash
export API_BASE_URL=http://localhost:8080
export LOG_LEVEL=DEBUG
python -m seaf_mcp.server
```

### Валидация каталога
```bash
python test_catalog.py
```

## Тестирование с curl

Для тестирования REST API напрямую (без MCP):

```bash
# Проверка здоровья
curl http://localhost:8080/health

# Версии
curl http://localhost:8080/seaf-core/api/core/storage/versions

# Произвольное выражение JSONata через POST
curl -X POST http://localhost:8080/seaf-core/api/core/storage/jsonata \
  -H "Content-Type: application/json" \
  -d '{"query": "($keys($))"}'

# С параметрами на демо-стенде ArchTool 2026.36.0 (INSTALL.md, 3.C)
# В MCP seaf_jsonata_query доступен только query
curl -X POST http://127.0.0.1:18090/seaf-core/api/core/storage/jsonata \
  -H "Content-Type: application/json" \
  -d '{"query":"($params.x)","params":{"x":"ok"}}'

# Поиск (прямой REST; этот endpoint скрыт из стандартного MCP-каталога)
curl -X POST http://localhost:8080/seaf-core/api/core/storage/search/search-run \
  -H "Content-Type: application/json" \
  -d '{"choice": "seaf.company.systems", "filters": [], "searchQuery": "бронирование"}'
```
