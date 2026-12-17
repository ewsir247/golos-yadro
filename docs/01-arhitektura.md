# Архитектура

Платформа одновременно ведёт несколько независимых ИИ-менеджеров. У каждого свои опубликованные кампании, исходящие номера и очередь. Ядро не знает, что такое зерно, клиника или доставка: оно исполняет JSON опубликованной версии.

## Контекст

```mermaid
flowchart LR
  subgraph ui [Next.js]
    Constructor[Конструктор 5 блоков]
    Base[База и обзвон]
    Live[Разговор WebRTC]
    Results[Результаты]
  end

  subgraph api [FastAPI]
    Campaigns[Публикация версий]
    Import[Импорт CSV]
    Session[VoiceSession]
    Post[Постзвонок]
  end

  ui -->|REST| api
  Live -->|WS PCM| Session
  Campaigns --> PG[(PostgreSQL)]
  Import --> PG
  Post --> PG
  Session --> Redis[(Redis)]
  Dialer[Dialer worker] --> Redis
  Dialer --> PG
  Dialer --> Port[TelephonyPort]
  Session --> Port
  Port --> Telnyx[Telnyx]
  Port --> WebRTC[WebRTC тест]
  Port -. позже .-> FS[FreeSWITCH / Zadarma]
```

## Два контура

Голосовой контур и постзвонок не делят одну транзакцию и не делят один промпт.

```mermaid
sequenceDiagram
  participant PSTN as Абонент
  participant ATS as TelephonyPort
  participant V as VoiceSession
  participant R as Redis
  participant W as Post-call worker
  participant PG as Postgres

  PSTN->>ATS: RTP / media WS
  ATS->>V: PCM кадры
  V->>V: Silero VAD, endpoint 400 мс
  V->>V: STT final
  V->>V: LLM стрим речи
  V->>V: нормализация в произносимый текст
  V->>ATS: TTS чанки
  Note over V,R: слоты только с confirm_policy, транскрипт в Redis
  ATS-->>V: VAD speech_start во время TTS
  V->>ATS: clearAudio и отмена TTS
  ATS->>V: hangup
  V->>R: финальный транскрипт
  W->>R: забрать сессию
  W->>W: извлечение схемы, provenance, правила осей
  W->>PG: документ, case_items, оси, action_runs, deliveries
```

### Контур 1. Real-time

Процесс `voice`. На горячем пути нет записи бизнес-документа в Postgres: только кольцевой буфер транскрипта и кандидаты слотов в Redis (и периодический checkpoint раз в 20 секунд в `transcript_segments`, чтобы падение процесса не стирало разговор).

Вход и выход звука идут только через `TelephonyPort`. WebRTC-тест из браузера — ещё один адаптер, не отдельный бот.

### Контур 2. Post-call

Процесс `worker`, та же кодовая база, другая команда. Стартует по событию `call.ended` и дополнительно подбирает зависшие сессии. Делает четыре независимые записи осей, материализует коллекции 1:N, ставит действия и доставку. Идемпотентность: уникальный `idempotency_key` вставляется в статусе `pending` до HTTP-вызова.

## Порт ОАТС

Единый интерфейс, реализация выбирается `TELEPHONY_PROVIDER`.

| Метод | Смысл |
|---|---|
| `connect` | Поднять адаптер |
| `list_caller_ids` | Номера, которые можно привязать к менеджеру |
| `dial(to, from, command_id, client_state)` | Исходящий. Повтор того же `command_id` не создаёт второй вызов |
| `send_audio` | Кадры PCM в сторону абонента |
| `clear_audio` | Выкинуть буфер TTS. Это и есть barge-in |
| `hangup(reason)` | Завершение, в том числе `silence` |
| `on_call_event` | Приём событий. Уникальность `(call_id, provider_event_id)` |

Адаптеры: `webrtc_test` (день 2), `telnyx` (день 3), заглушки `zadarma`, `telphin`, `novofon`, `freeswitch_esl` с тем же протоколом и явной ошибкой `not_implemented`, чтобы смена провайдера не расползалась по ядру.

Почему Telnyx первым: media streaming по WebSocket и предсказуемая задержка важнее локального номера на хакатоне. Российский номер не требует переписывать ядро — это второй класс, реализующий тот же порт. Голос Alena/Jane включается сменой `TTS_PROVIDER`, а не сменой АТС.

## Публикация без рестарта

```mermaid
flowchart TD
  Draft[Черновик в UI] --> Validate[JSON Schema + пробный прогон правил]
  Validate --> Insert[INSERT campaign_versions]
  Insert --> Pointer[UPDATE campaigns.current_version_id]
  Pointer --> Cache[Redis SET campaign:id:current]
  Cache --> NewCalls[Новые звонки читают новую версию]
  Old[Уже идущий звонок] --> Pinned[calls.campaign_version_id не меняется]
```

Кэш инвалидируется публикацией, не таймером «раз в минуту надеемся». TTL страхующий — 5 секунд, на случай потерянного сообщения.

## Параллельные менеджеры

Воркер дайлера берёт job под `SELECT … FOR UPDATE SKIP LOCKED` и держит lease 60 секунд. Лимиты: `max_concurrent` кампании и один активный дозвон на `caller_id`. Чужой менеджер не видит чужие контакты: все выборки фильтруются `manager_id`.

## Наблюдаемость

Каждый ход пишет `turn_metrics`: VAD, STT, TTFT LLM, TTFB TTS, e2e, barge-in. Это критерий приёмки, не дашборд «на потом». Структурные логи несут `call_id` и `campaign_version_id`.

## Чего в ядре нет специально

- Отраслевых `if culture == wheat`.
- Исполнения произвольного Python/JS из конструктора.
- Записи цен силами речевой модели без provenance.
- Смешения «не дозвонились» и «отказался продавать» в одном поле.
