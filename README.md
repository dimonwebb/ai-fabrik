# Fabrik Agent Factory

Платформа оркестрации AI-команды разработки на Python + LangGraph + OpenAI.

## Что умеет сейчас

- PM-оркестратор формирует команду и планирует backlog.
- Сотрудники (analyst/developer/tester/devops и т.д.) выполняют назначения.
- Celery + Redis для фонового исполнения run.
- Полный журнал в Postgres: события графа, назначения, отчеты, артефакты.
- Учет token usage по каждому run (`prompt/completion/total`).
- Web UI:
  - постановка задачи,
  - загрузка ТЗ/документов,
  - очередь запусков,
  - граф исполнения,
  - статусы,
  - вопросы на уточнение (`waiting_for_info`),
  - управление навыками.

## Новое в MVP 2.0

1. **Документы ТЗ**
- Upload файлов (`txt/md/pdf/docx/...`) к run.
- Извлечение текста и использование в контексте PM/сотрудников.
- Чанкинг + retrieval по релевантности (RAG-lite).

2. **Human-in-the-loop**
- PM может вернуть `needs_info`.
- В БД сохраняются вопросы.
- В UI можно ответить на вопрос и автоматически продолжить run.

3. **Workspace execution**
- Для каждого run создается рабочая директория.
- Сотрудники могут предложить `file_changes` и `commands`.
- DevOps skill применяет файлы и запускает build/test команды.
- Результаты команд сохраняются в `run_artifacts`.

4. **GitLab delivery skill**
- Отправка результатов из workspace в GitLab через API:
  - commit в branch,
  - optional merge request.
  - optional auto-merge MR,
  - генерация `.gitlab-ci.yml` для автопередеплоя (через SSH deploy job).

5. **Self-improve mode (фабрика пишет себя)**
- Флаг run `self_mode`.
- Skill `self_refactor` управляет разрешением self-режима.
- При `allow_self_mode=true` и `self_mode=true` фабрика может работать прямо в своем repo path.

## Навыки

Каталог: `skills/*.json`.

- `internet_search`
- `image_analysis`
- `telegram_notify`
- `devops_pipeline`
- `gitlab_delivery`
- `self_refactor`

Все настраиваются через `/skills`.

## БД и миграции

Используется Alembic (`migrations/`).

```bash
alembic upgrade head
```

При старте `web` и `worker` миграции запускаются автоматически.

## Docker запуск

`postgres` и `redis` НЕ поднимаются в compose, используются внешние инстансы.
`gitlab` поднимается в compose как встроенный сервис для self-update через API/CI.

```bash
cp .env.example .env
# укажите OPENAI_API_KEY

docker compose up --build -d
```

UI:
- `http://localhost:8097`
- `http://localhost:8097/skills`

Проверка:

```bash
docker compose ps
docker compose logs -f web
docker compose logs -f worker
```

## Переменные окружения

См. `.env.example`.

Ключевые:
- `POSTGRES_*`
- `REDIS_*`
- `WORKSPACE_ROOT`
- `UPLOAD_ROOT`
- `DOCKER_WEB_PORT`

## Ключевые файлы

- `app/agent_factory.py` - PM/сотрудники/граф/решения `needs_info`.
- `app/services.py` - orchestration run, документы, workspace, GitLab delivery.
- `app/main.py` - web/API + upload + ответы на вопросы.
- `app/models.py` - SQLAlchemy модели (runs/docs/questions/artifacts).
- `migrations/` - Alembic.
- `skills/` - декларативный каталог навыков.
