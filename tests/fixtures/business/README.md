# M01: стенд ArchTool с бизнес-модулем

Источник снимков — публичная демо-модель `seaf-metamodel` на коммите
`3854ae1fdfde2f3a5beaada942bc4ad99f75342a`. Ядро — ArchTool `2026.36.0`,
хэш архитектуры — `9a99e00859695d7a27a853c809b419faddae2f56`.

## Запуск

Из корня `seaf-mcp` (нужны Docker, Git и окружение с `requirements-dev.txt`):

```bash
METAMODEL_COMMIT=3854ae1fdfde2f3a5beaada942bc4ad99f75342a
IMAGE=seaf/seaf-archtool-core@sha256:fbb51b79e057fb6abd7ce243323ca592edb0554f9228966e060fcc09f5189d87
STANDS=$(mktemp -d /tmp/seaf-m01.XXXXXX)
METAMODEL="$STANDS/seaf-metamodel"
git clone https://github.com/aberkromb/seaf-metamodel.git "$METAMODEL"
mkdir "$STANDS/biz"
git -C "$METAMODEL" archive "$METAMODEL_COMMIT" | tar -xf - -C "$STANDS/biz"

docker run -d --name seaf-m01-biz --platform linux/amd64 \
  -p 127.0.0.1:18090:8080 \
  --mount "type=bind,source=$STANDS/biz,target=/var/www/public/workspace/m01,readonly" \
  -e VUE_APP_DOCHUB_ROOT_MANIFEST=workspace/m01/dochub.yaml "$IMAGE"
docker logs -f seaf-m01-biz
```

На arm64 Docker запускает `linux/amd64` через эмуляцию. Прогрев занимает около
9 минут, на некоторых машинах дольше. Если имя контейнера или порт заняты,
выберите свои, не останавливайте и не перезапускайте чужой стенд. `Ctrl+C`
выходит из просмотра журнала, не останавливая контейнер.

## Готовность и снятие снимка

Сначала проверьте API версий и JSONata. Код ответа `200` сам по себе недостаточен:
`archHash` должен совпадать с указанным выше, а счётчик изменений должен быть
не меньше четырёх.

```bash
API=http://127.0.0.1:18090/seaf-core/api/core/storage
curl -fsS "$API/versions"
curl -fsS "$API/jsonata" -H 'Content-Type: application/json' \
  -d '{"query":"($count($keys($lookup($, \"seaf.company.business.changes\"))))"}'
```

Валидаторы проверяйте отдельно: в `/problems/` должны быть все 21 ID из
`registry.yaml → validators` и строка группы `seaf.metamodel.business`.
Пустые `items` в строке не означают, что валидатор не готов.

```bash
REGISTRY="$STANDS/biz/docs/business-module/registry.yaml"
curl -fsS "$API/problems/" > "$STANDS/problems.json"
.venv/bin/python - "$REGISTRY" "$STANDS/problems.json" <<'PY'
import json, sys, yaml
from pathlib import Path
r = yaml.safe_load(Path(sys.argv[1]).read_text())
rows = json.loads(Path(sys.argv[2]).read_text())
group = r['package']['validators_group']
expected = {f"{group}.{v['name']}" for v in r['validators']}
ids = {row['id'] for row in rows}
assert len(expected) == 21 and expected == {i for i in ids if i.startswith(group + '.')}
assert group in ids
PY

.venv/bin/python tests/fixtures/business/snapshot.py http://127.0.0.1:18090 --registry "$REGISTRY"
SEAF_BIZ_IT_URL=http://127.0.0.1:18090 .venv/bin/pytest tests/test_integration_business.py
```

Скрипт делает только запросы чтения (`GET /versions`, `GET /problems/`,
`POST /jsonata` с фиксированными выражениями и `$params`). Для публикации снимка
он проверяет контрольную сумму закреплённого `registry.yaml`, версию ядра и
хэш до и после чтения, префикс `demo.` у ключей `changes` и отсутствие
посторонних ID (включая ссылки на отсутствующие объекты) в снимке. Не запускайте публикацию на произвольной модели. Чтение и проверки
завершаются до записи файлов. Для отдельной генерации `links.json` передайте
`--registry "$REGISTRY"` без URL; `--output-dir` позволяет записать копию для сверки.

| Файл | Содержимое |
|---|---|
| `manifest_schema.json` | `$manifestschema()` для 23 бизнес-разделов, пяти патчей и `seaf.company.systems` с картой `integrations`. Корневые `$defs` — транзитивное замыкание ссылок; `$ref` на `$rels` сохранены, сам `$rels` не публикуется. |
| `objects.json` | Шесть полных объектов `{id, section, entity}`. |
| `targets_index.json` | `{id, section, title}` для целей графовых ссылок шести объектов; ID в нескольких разделах даёт несколько строк. Охват не является связью по §4.3 спецификации. |
| `incoming.json` | `{ID цели: {раздел: [{id, v}]}}` для двух целей. Это кандидаты (подстрока), как в запросе `get_relations`, а не уже найденные точные связи. |
| `entities.json` | Заголовки и описания `$.entities` для тех же разделов, что в схеме. |
| `problems.json` | Строки группы и 21 валидатора бизнес-модуля, без других групп. |
| `versions.json` | Полный ответ `/versions`. |
| `links.json` | Независимый от портала эталон связей из реестра: 128 + 6 исходных записей, 200 развёрнутых пар `(entity, path)`. |

После работы можно удалить **свой** контейнер `docker rm -f seaf-m01-biz`.
Инструкция для [контрольного стенда без модуля](../nobiz/README.md).
