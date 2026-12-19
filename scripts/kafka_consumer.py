"""Run the optional Kafka application consumer group.

Examples:
    python scripts/kafka_consumer.py --once --max-messages 100
    python scripts/kafka_consumer.py --duration 30  # graceful stop after 30s

Requires KAFKA_ENABLED=true, KAFKA_CONSUMER_ENABLED=true and aiokafka installed.
Offsets are committed manually after idempotent business processing or explicit
dead-lettering; the transactional outbox + Celery consumer remains the default
lightweight path. Exit 2 on unavailable/failed startup, 0 on completed drain.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "apps" / "api"
for path in (str(ROOT), str(API_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)


async def _run(args: argparse.Namespace) -> dict:
    from app.core.config import settings
    from app.db.database import AsyncSessionLocal, engine
    from app.services.kafka_consumer import KafkaBusinessConsumer, kafka_consumer_status
    from app.services.kafka_transport import close_producer

    if not settings.KAFKA_ENABLED or not settings.KAFKA_CONSUMER_ENABLED:
        return {
            "status": "DISABLED",
            "reason": "KAFKA_ENABLED and KAFKA_CONSUMER_ENABLED must both be true",
            "consumer": kafka_consumer_status(),
        }
    consumer = KafkaBusinessConsumer(AsyncSessionLocal)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass  # Windows signal handler limitations; KeyboardInterrupt still stops

    try:
        if args.once:
            summary = await consumer.consume_once(
                max_messages=args.max_messages, stop_event=stop_event
            )
            return {"status": "OK", "summary": summary, "consumer": kafka_consumer_status()}
        if args.duration:
            async def _timer():
                await asyncio.sleep(max(0.1, float(args.duration)))
                stop_event.set()

            timer = asyncio.create_task(_timer())
            try:
                await consumer.run(stop_event=stop_event)
            finally:
                timer.cancel()
            return {
                "status": "OK",
                "stopped": True,
                "processed_total": consumer.processed_total,
                "dead_lettered_total": consumer.dead_lettered_total,
                "rebalance_events": consumer.rebalance_events,
                "consumer": kafka_consumer_status(),
            }
        await consumer.run(stop_event=stop_event)
        return {"status": "OK", "stopped": True, "consumer": kafka_consumer_status()}
    except Exception as exc:  # noqa: BLE001 - CLI boundary, sanitized
        return {"status": "UNAVAILABLE", "error": type(exc).__name__}
    finally:
        await consumer.stop()
        try:
            await close_producer()
        finally:
            await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="poll one bounded batch and exit")
    parser.add_argument("--max-messages", type=int, default=None)
    parser.add_argument("--duration", type=float, default=None, help="run loop for N seconds")
    args = parser.parse_args()
    result = asyncio.run(_run(args))
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("status") in {"OK", "DISABLED"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
