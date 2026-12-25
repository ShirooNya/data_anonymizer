import json
import logging
import sys
from datetime import datetime, timezone

# Разрешённые поля extra: исключает случайную утечку PII (text, body, value и т.п.) в логи
_ALLOWED_EXTRA_FIELDS = frozenset({
    "request_id",
    "method",
    "path",
    "status_code",
    "duration_ms",
    "source",
    "rule_id",
    "rule_name",
    "rules_count",
    "rules_version",
    "error_type",
    "reason",
    "detected_count",
    "batch_size",
    "cache_status",
    "cache_operation",
    "operation_type",
    "task_id",
    "task_status",
    "file_ext",
    "file_size_bytes",
    "progress",
    "queue_name",
    "total_entities",
    "error_code",
})


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in _ALLOWED_EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload["error_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(numeric_level)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())

    root.handlers.clear()
    root.addHandler(handler)
