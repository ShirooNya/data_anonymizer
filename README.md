# Sensitive Data Anonymizer (SDA)

Микросервис для автоматического обнаружения и маскирования чувствительных данных (ПДн) в текстах и файлах по настраиваемым правилам.

Поддерживает синхронное маскирование текста/батчей в реальном времени, динамическое управление правилами (CRUD + `dry-run`), версионируемый кэш ответов в Redis, сбор обезличенной статистики и асинхронную потоковую обработку `.txt` / `.csv` файлов через RabbitMQ с Dead Letter Queue (DLX/DLQ).

## Возможности

- **Синхронное маскирование:** `POST /api/v1/mask/text` и `POST /api/v1/mask/batch` (email, телефон, ФИО, паспорт, СНИЛС, банковские карты с проверкой Луна и др.).
- **Стратегии маскирования:** `partial`, `full`, `hash` (SHA-256), с переопределением на уровне запроса или правила.
- **Динамические правила:** CRUD `/api/v1/rules`, сидинг дефолтного набора в PostgreSQL, `POST /api/v1/rules/dry-run` для безопасной проверки регулярки до сохранения, защита от ReDoS (`compile_safe_regex`).
- **Кэширование и отказоустойчивость (fail-open):**
  - `RuleCache` в памяти с TTL, fallback на встроенные правила при сбое PostgreSQL и мгновенной инвалидацией при изменении правил.
  - Кэш ответов в Redis с ключами на SHA-256 и автоматической инвалидацией через `RuleSnapshot.version` (без `KEYS *` / `FLUSHDB`). При падении Redis API продолжает работать с заголовком `X-Cache: BYPASS`.
- **Аудит и статистика:** фоновая запись агрегированных метрик в `masking_events` и отчёт `GET /api/v1/stats` (количество запросов, разбивка по типам сущностей, cache hit ratio, avg и p95 latency).
- **Асинхронная обработка файлов:** `POST /api/v1/tasks/upload` (`202 Accepted`) -> RabbitMQ (`aio-pika`, durable queue + DLX/DLQ) -> отдельный `worker` с потоковым чтением `.txt` / `.csv`, прогрессом `0–100%`, атомарной записью результата (`output.tmp` -> `os.replace`) и скачиванием через `GET /api/v1/tasks/{task_id}/download`.
- **Zero PII инвариант:**
  - В логи попадают только разрешённые поля (allowlist в `src/core/logging.py`).
  - В Redis-ключах хранятся только SHA-256 хэши.
  - В таблице `masking_events` — только счётчики по типам сущностей.
  - В таблице `tasks`, RabbitMQ и путях на диске — только `task_id` и расширение (`.txt`/`.csv`), без исходного имени файла.

## Архитектура

```mermaid
flowchart LR
    Client["Client (HTTP / Swagger)"]

    subgraph API["api (FastAPI)"]
        Sync["/api/v1/mask, /rules, /stats"]
        Async["/api/v1/tasks/*"]
    end

    subgraph Infra["Infrastructure"]
        PG[("PostgreSQL")]
        RD[("Redis")]
        MQ["RabbitMQ (mask_tasks + DLX/DLQ)"]
        VOL[("task_files volume (/data/tasks)")]
    end

    Worker["worker (aio-pika + streaming)"]

    Client --> Sync
    Client --> Async
    Sync --> PG
    Sync --> RD
    Async --> VOL
    Async --> PG
    Async --> MQ
    MQ -->|"prefetch=1"| Worker
    Worker --> PG
    Worker --> VOL
```

## Стек

- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic
- **Хранилища:** PostgreSQL 15 (`asyncpg`), Redis 7
- **Очередь:** RabbitMQ 3 (Management UI), `aio-pika`
- **Инфраструктура:** Docker, Docker Compose
- **Тесты:** `pytest`, `pytest-asyncio`, `httpx` (полный прогон без Docker)

## Быстрый старт (Docker Compose)

1. Клонируй репозиторий и создай `.env`:
   ```bash
   cp .env.example .env
   ```
   При необходимости замени пароли `POSTGRES_PASSWORD` и `RABBITMQ_PASS`.

2. Запусти весь стек:
   ```bash
   docker compose up --build
   ```
   При старте контейнер `api` автоматически применит миграции (`alembic upgrade head`), засеет дефолтные правила (`python -m src.db.seed`) и запустит Uvicorn. Контейнер `worker` подключится к RabbitMQ и начнёт слушать очередь `mask_tasks`.

3. Полезные адреса:
   - **Swagger UI:** http://localhost:8000/docs
   - **Healthcheck:** http://localhost:8000/health
   - **RabbitMQ Management UI:** http://localhost:15672 (логин/пароль из `.env`, по умолчанию `guest` / `guest`)

## API

### Синхронное маскирование

| Метод | Путь | Описание |
| --- | --- | --- |
| `POST` | `/api/v1/mask/text` | Маскирование одного текста |
| `POST` | `/api/v1/mask/batch` | Пакетное маскирование списка текстов |

Пример запроса:
```bash
curl -X POST http://localhost:8000/api/v1/mask/text \
  -H "Content-Type: application/json" \
  -d '{"text": "Email: ivan@example.com, тел: +7 999 123-45-67"}'
```

В ответе возвращаются служебные заголовки наблюдаемости:
- `X-Request-ID` — идентификатор запроса для трассировки логов
- `X-Process-Time-Ms` — время обработки
- `X-Cache` — `HIT`, `MISS` или `BYPASS`
- `X-Rules-Source` — `database` или `fallback`
- `X-Rules-Version` — хэш версии активного набора правил

### Правила маскирования

| Метод | Путь | Описание |
| --- | --- | --- |
| `GET` | `/api/v1/rules` | Список правил (`?active_only=true`) |
| `GET` | `/api/v1/rules/{rule_id}` | Получить правило по ID |
| `POST` | `/api/v1/rules` | Создать правило (`201`, конфликт имени `409`) |
| `PATCH` | `/api/v1/rules/{rule_id}` | Частично обновить правило |
| `DELETE` | `/api/v1/rules/{rule_id}` | Удалить правило (`204`) |
| `POST` | `/api/v1/rules/dry-run` | Протестировать регулярку на примере текста без сохранения |

### Статистика

| Метод | Путь | Описание |
| --- | --- | --- |
| `GET` | `/api/v1/stats` | Агрегаты за период (`?from_dt=...&to_dt=...`, ISO 8601, UTC) |

### Асинхронная обработка файлов

| Метод | Путь | Описание |
| --- | --- | --- |
| `POST` | `/api/v1/tasks/upload` | Загрузить `.txt` / `.csv` (`multipart/form-data`), возвращает `202` + `task_id` |
| `GET` | `/api/v1/tasks/{task_id}` | Статус (`PENDING` / `PROCESSING` / `COMPLETED` / `FAILED`), `progress`, `total_entities`, `lead_time_ms` |
| `GET` | `/api/v1/tasks/{task_id}/download` | Скачать результат (`409` если ещё не готово, `404` если не найдено) |

Пример:
```bash
# 1. Загрузка файла
curl -X POST http://localhost:8000/api/v1/tasks/upload \
  -F "file=@sample.txt"

# 2. Проверка статуса
curl http://localhost:8000/api/v1/tasks/<task_id>

# 3. Скачивание результата
curl -OJ http://localhost:8000/api/v1/tasks/<task_id>/download
```

## Переменные окружения

Основные переменные (см. `.env.example` и `src/core/config.py`):

| Переменная | По умолчанию | Описание |
| --- | --- | --- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | — | Учётные данные PostgreSQL |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `localhost` / `5432` | Адрес PostgreSQL |
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_DB` | `localhost` / `6379` / `0` | Подключение к Redis |
| `RABBITMQ_USER` / `RABBITMQ_PASS` | `guest` / `guest` | Учётные данные RabbitMQ |
| `RABBITMQ_HOST` / `RABBITMQ_PORT` | `localhost` / `5672` | Адрес RabbitMQ |
| `RABBITMQ_PREFETCH_COUNT` | `1` | Сколько задач воркер берёт одновременно |
| `MASK_CACHE_ENABLED` / `MASK_CACHE_TTL_SECONDS` | `true` / `300` | Включение и TTL кэша ответов в Redis |
| `RULES_CACHE_TTL_SECONDS` / `RULES_FALLBACK_TTL_SECONDS` | `60.0` / `10.0` | TTL кэша правил и negative fallback |
| `TASK_STORAGE_DIR` | `/data/tasks` | Директория общего volume для файлов задач |
| `TASK_MAX_UPLOAD_BYTES` | `20971520` | Макс. размер загружаемого файла (20 МБ) |
| `TASK_CHUNK_CHARS` / `TASK_MAX_LINE_CHARS` | `65536` / `1048576` | Размер буфера и лимит длины одной строки |
| `TASK_PROGRESS_STEP` | `10` | Шаг обновления прогресса в БД (%) |
| `LOG_LEVEL` | `INFO` | Уровень JSON-логирования |

## Структура проекта

```text
src/
├── api/            # Роутеры FastAPI (v1: mask, rules, stats, tasks) и DI
├── cache/          # Клиент Redis и версионируемый кэш ответов
├── core/           # Конфиг (Pydantic Settings) и JSON-логирование (allowlist)
├── db/             # Сессия SQLAlchemy, модели (rule, masking_event, task), seed
├── engine/         # Детектор, маскировщик, валидаторы, ReDoS-защита, RuleCache
├── queue/          # Топология RabbitMQ (DLX/DLQ) и RabbitMQPublisher (aio-pika)
├── repositories/   # PostgresStatsRepository и PostgresTaskRepository
├── schemas/        # Pydantic-схемы запросов и ответов
├── services/       # Бизнес-логика (mask, rule, stats, task, file_masker)
├── storage/        # FileStorage Protocol и LocalFileStorage
└── worker/         # Отдельный процесс воркера (python -m src.worker.main)
migrations/         # Миграции Alembic
tests/
├── unit/           # Юнит-тесты движка, кэша, репозиториев, storage, file_masker, worker
└── integration/    # Интеграционные тесты API (без Docker)
```

## Запуск тестов

Все тесты изолированы от внешних сервисов (используются `InMemoryRuleSession`, `FakeRedis`, `InMemoryStatsRepository`, `InMemoryTaskRepository`, `FakeTaskQueuePublisher` и `tmp_path`) и выполняются за несколько секунд без Docker:

```bash
# Windows PowerShell
.venv\Scripts\pytest.exe
.venv\Scripts\pytest.exe --cov=src --cov-report=term-missing

# Linux / macOS
pytest
pytest --cov=src --cov-report=term-missing
```
