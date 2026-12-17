"""Минимальный каркас API для запуска из коробки.

Полное ядро описано в docs/. Этот процесс только проверяет, что стек жив,
и отдаёт карту модулей. Бизнес-логики кампаний здесь намеренно нет.
"""

from fastapi import FastAPI

app = FastAPI(title="Голос-Ядро", version="0.1.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "golos-yadro"}


@app.get("/ready")
def ready() -> dict:
    from app.migrate import ping

    ping()
    return {"status": "ready"}
