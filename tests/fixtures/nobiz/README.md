# M01: контрольный ArchTool без бизнес-модуля

Тот же образ `seaf/seaf-archtool-core@sha256:fbb51b79e057fb6abd7ce243323ca592edb0554f9228966e060fcc09f5189d87`
(`linux/amd64`, ядро `2026.36.0`) и тот же коммит метамодели
`3854ae1fdfde2f3a5beaada942bc4ad99f75342a`, что на [бизнес-стенде](../business/README.md).
Хэш архитектуры — `3d2f16fdfa349a375962d977d3cd0df8de1c44f9`.

## Запуск

Из корня `seaf-mcp` задайте `METAMODEL_COMMIT`, `IMAGE`, `STANDS` и `METAMODEL`,
как в инструкции бизнес-стенда (его контейнер запускать необязательно). Все
изменения ниже делаются в новой распакованной копии, не в репозитории метамодели.

```bash
mkdir "$STANDS/nobiz"
git -C "$METAMODEL" archive "$METAMODEL_COMMIT" | tar -xf - -C "$STANDS/nobiz"
cp -R tests/fixtures/nobiz/manifest "$STANDS/nobiz/m01-example"
.venv/bin/python - "$STANDS/nobiz" <<'PY'
import shutil, sys
from pathlib import Path
root = Path(sys.argv[1])
packages = root / '_metamodel_/packages.yaml'
dochub = root / 'dochub.yaml'
for path, before, after in [
    (packages, '  - seaf-company-business/package.yaml\n', ''),
    (dochub, '  - repo.yaml\n', '  - m01-example/_root.yaml\n'),
]:
    text = path.read_text(encoding='utf-8')
    assert text.count(before) == 1, path
    path.write_text(text.replace(before, after), encoding='utf-8')
shutil.rmtree(root / 'architecture/business_demo')
PY

docker run -d --name seaf-m01-nobiz --platform linux/amd64 \
  -p 127.0.0.1:18091:8080 \
  --mount "type=bind,source=$STANDS/nobiz,target=/var/www/public/workspace/m01,readonly" \
  -e VUE_APP_DOCHUB_ROOT_MANIFEST=workspace/m01/dochub.yaml "$IMAGE"
docker logs -f seaf-m01-nobiz
```

Вместо `repo.yaml` загружается маленький манифест `example.*` с интеграцией,
компонентом, сервисом, продуктом, процессом, целями и человеком. ID
`example.shared.catalog` присутствует в разделах систем и продуктов.
После сообщения о готовности проверка через HTTP:

```bash
API=http://127.0.0.1:18091/seaf-core/api/core/storage
curl -fsS "$API/versions"
curl -fsS "$API/jsonata" -H 'Content-Type: application/json' \
  -d '{"query":"({\"business_changes\": $count($keys($lookup($, \"seaf.company.business.changes\"))), \"systems\": $count($keys($lookup($, \"seaf.company.systems\")))})"}'
```

Ожидается `business_changes: 0` и `systems: 2`.

## Снятие и проверка эталона

`baseline.json` — разобранные JSON-ответы старого MCP, не сырые строки и не
ответы ArchTool. Снимайте его только с контрольного манифеста кодом `e6e1498`,
даже если текущая ветка уже содержит более новые изменения MCP. Перед записью
скрипт проверяет ID в ответах и проверяет `/versions` до и после вызовов:

```bash
git worktree add --detach "$STANDS/baseline-src" e6e1498
.venv/bin/python tests/fixtures/nobiz/capture.py http://127.0.0.1:18091 --source "$STANDS/baseline-src"
SEAF_NOBIZ_IT_URL=http://127.0.0.1:18091 .venv/bin/pytest tests/test_regression_no_business.py
git worktree remove "$STANDS/baseline-src"
```

Регрессия вызывает текущий MCP; ключи объектов сравниваются без учёта порядка,
массивы — с учётом порядка. Исключения добавляются только в явный список
`ALLOWED_DIFFERENCES` в тесте, не перезаписью старого эталона.
После работы можно удалить **свой** контейнер `docker rm -f seaf-m01-nobiz`.
