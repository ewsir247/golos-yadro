"""Единый порт ОАТС. Провайдер меняется конфигом, не кодом ядра.

Реализации MVP:
  webrtc_test — браузерный канал в тот же VoiceSession
  telnyx      — Call Control + media websocket
Заглушки после MVP (тот же интерфейс):
  zadarma, telphin, novofon, freeswitch_esl
"""

from __future__ import annotations

from typing import Protocol


class TelephonyPort(Protocol):
    provider: str

    async def connect(self) -> None: ...

    async def list_caller_ids(self) -> list[str]: ...

    async def dial(
        self,
        *,
        to_e164: str,
        from_e164: str,
        command_id: str,
        client_state: str,
    ) -> str:
        """Возвращает provider_call_id. Повтор с тем же command_id не создаёт второй звонок."""

    async def send_audio(self, call_id: str, pcm16_frame: bytes) -> None: ...

    async def clear_audio(self, call_id: str) -> None:
        """Barge-in: выкинуть буфер TTS у провайдера. Цель — тишина ≤ 500 мс."""

    async def hangup(self, call_id: str, reason: str) -> None: ...


class CallEventSink(Protocol):
    async def on_call_event(self, provider: str, provider_event_id: str, event: dict) -> None:
        """Идемпотентно по (provider, provider_event_id). Повтор — no-op."""
