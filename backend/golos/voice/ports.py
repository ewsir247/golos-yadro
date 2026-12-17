"""Порты голосового контура. Провайдеры подменяются без смены VoiceSession.

STT:  deepgram (по умолчанию, низкая задержка) | yandex (RU-комплаенс)
TTS:  elevenlabs flash (натуральность) | yandex speechkit (Alena / Jane)
LLM:  любой streaming-чат с TTFT ≤ 450 мс P90. Слот-экстракция полного
      документа в горячий контур не входит — это контур 2.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol


class SttPort(Protocol):
    async def stream(self, pcm16_frames: AsyncIterator[bytes]) -> AsyncIterator[dict]:
        """События: {type: partial|final, text, t_ms}."""


class TtsPort(Protocol):
    async def synthesize(
        self, speech_text: str, *, voice_id: str, prosody: dict
    ) -> AsyncIterator[bytes]:
        """Поток PCM. Первый чанк — TTFB. Отмена задачи = обрыв синтеза (barge-in)."""


class LlmPort(Protocol):
    async def stream_speech(self, messages: list[dict]) -> AsyncIterator[str]:
        """Только произносимый текст. JSON слотов модель в этот поток не пишет."""
