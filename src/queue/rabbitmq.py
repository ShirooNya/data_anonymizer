import asyncio
from dataclasses import dataclass
import json
import logging
from typing import Protocol
import uuid

from src.core.config import Settings, settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TaskMessage:
    task_id: uuid.UUID
    request_id: str | None = None

    def to_bytes(self) -> bytes:
        payload: dict[str, str] = {"task_id": str(self.task_id)}
        if self.request_id is not None:
            payload["request_id"] = self.request_id
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    @classmethod
    def from_bytes(cls, raw: bytes) -> "TaskMessage":
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or "task_id" not in data:
            raise ValueError("Invalid task message payload: missing task_id")
        task_id = uuid.UUID(str(data["task_id"]))
        raw_request_id = data.get("request_id")
        request_id = str(raw_request_id) if raw_request_id is not None else None
        return cls(task_id=task_id, request_id=request_id)


class TaskQueuePublisher(Protocol):
    async def publish(self, message: TaskMessage) -> None: ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...


async def declare_topology(channel, cfg: Settings):
    import aio_pika

    dlx = await channel.declare_exchange(
        cfg.rabbitmq_dlx_exchange,
        type=aio_pika.ExchangeType.DIRECT,
        durable=True,
    )
    dlq = await channel.declare_queue(
        cfg.rabbitmq_dlq,
        durable=True,
    )
    await dlq.bind(dlx, routing_key=cfg.rabbitmq_dlq_routing_key)

    exchange = await channel.declare_exchange(
        cfg.rabbitmq_exchange,
        type=aio_pika.ExchangeType.DIRECT,
        durable=True,
    )
    queue = await channel.declare_queue(
        cfg.rabbitmq_queue,
        durable=True,
        arguments={
            "x-dead-letter-exchange": cfg.rabbitmq_dlx_exchange,
            "x-dead-letter-routing-key": cfg.rabbitmq_dlq_routing_key,
        },
    )
    await queue.bind(exchange, routing_key=cfg.rabbitmq_routing_key)
    return exchange, queue


class RabbitMQPublisher:
    def __init__(self, cfg: Settings = settings):
        self._cfg = cfg
        self._connection = None
        self._channel = None
        self._exchange = None
        self._lock = asyncio.Lock()

    async def _ensure_connected(self):
        if self._exchange is not None and self._connection is not None and not self._connection.is_closed:
            return self._exchange

        async with self._lock:
            if (
                self._exchange is not None
                and self._connection is not None
                and not self._connection.is_closed
            ):
                return self._exchange

            import aio_pika

            self._connection = await aio_pika.connect_robust(
                self._cfg.rabbitmq_url,
                timeout=self._cfg.rabbitmq_connect_timeout,
            )
            self._channel = await self._connection.channel(publisher_confirms=True)
            self._exchange, _ = await declare_topology(self._channel, self._cfg)
            return self._exchange

    async def publish(self, message: TaskMessage) -> None:
        import aio_pika

        exchange = await self._ensure_connected()
        amqp_message = aio_pika.Message(
            body=message.to_bytes(),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=str(message.task_id),
        )
        await exchange.publish(amqp_message, routing_key=self._cfg.rabbitmq_routing_key)
        logger.info(
            "Published masking task to RabbitMQ",
            extra={
                "task_id": str(message.task_id),
                "request_id": message.request_id,
                "queue_name": self._cfg.rabbitmq_queue,
            },
        )

    async def ping(self) -> bool:
        try:
            await self._ensure_connected()
            return True
        except Exception as exc:
            logger.warning(
                "RabbitMQ health probe failed",
                extra={"error_type": type(exc).__name__},
            )
            return False

    async def close(self) -> None:
        async with self._lock:
            if self._channel is not None and not self._channel.is_closed:
                await self._channel.close()
            if self._connection is not None and not self._connection.is_closed:
                await self._connection.close()
            self._exchange = None
            self._channel = None
            self._connection = None
