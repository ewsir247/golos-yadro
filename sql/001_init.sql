-- Голос-Ядро. Схема MVP.
-- Четыре оси контакта в кампании хранятся отдельными колонками и не сворачиваются в один статус.
-- Техническую ось пишет только дайлер. Бизнес-этап, следующее действие и отказ — правила постзвонка или человек.

create extension if not exists pgcrypto;

create table managers (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  description text not null default '',
  status text not null default 'active' check (status in ('active', 'paused')),
  created_at timestamptz not null default now()
);

create table caller_ids (
  id uuid primary key default gen_random_uuid(),
  manager_id uuid not null references managers(id),
  e164 text not null,
  provider text not null,
  provider_ref text,
  is_default boolean not null default false,
  unique (provider, e164)
);

create table campaigns (
  id uuid primary key default gen_random_uuid(),
  manager_id uuid not null references managers(id),
  name text not null,
  status text not null default 'draft' check (status in ('draft', 'active', 'paused', 'archived')),
  current_version_id uuid,
  default_timezone text not null default 'Europe/Moscow',
  created_at timestamptz not null default now()
);

create table campaign_versions (
  id uuid primary key default gen_random_uuid(),
  campaign_id uuid not null references campaigns(id),
  version int not null check (version > 0),
  config jsonb not null,
  published_at timestamptz,
  created_at timestamptz not null default now(),
  unique (campaign_id, version)
);

alter table campaigns
  add constraint campaigns_current_version_fk
  foreign key (current_version_id) references campaign_versions(id);

create table contacts (
  id uuid primary key default gen_random_uuid(),
  manager_id uuid not null references managers(id),
  e164 text not null,
  timezone text,
  display_name text,
  attributes jsonb not null default '{}'::jsonb,
  do_not_call boolean not null default false,
  created_at timestamptz not null default now(),
  unique (manager_id, e164)
);

-- Одна строка = один контакт внутри одной кампании. Оси независимы.
create table campaign_contacts (
  id uuid primary key default gen_random_uuid(),
  campaign_id uuid not null references campaigns(id),
  contact_id uuid not null references contacts(id),
  tech_status text not null default 'imported',
  business_stage text not null default 'new',
  next_action text not null default 'none',
  next_action_at timestamptz,
  refusal_code text,
  refusal_note text,
  schema_version int,
  data jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  attempt_count int not null default 0,
  last_call_id uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (campaign_id, contact_id),
  check (tech_status in (
    'imported', 'queued', 'dialing', 'ringing', 'answered', 'completed',
    'no_answer', 'busy', 'rejected', 'failed', 'silence_drop', 'cancelled'
  )),
  check (next_action in (
    'none', 'wait_window', 'retry_scheduled', 'callback_scheduled',
    'handoff_human', 'deliver_only', 'stop'
  ))
);

create index campaign_contacts_tech_idx on campaign_contacts (campaign_id, tech_status);
create index campaign_contacts_stage_idx on campaign_contacts (campaign_id, business_stage);
create index campaign_contacts_refusal_idx on campaign_contacts (campaign_id, refusal_code);
create index campaign_contacts_next_idx on campaign_contacts (campaign_id, next_action_at);
create index campaign_contacts_data_gin on campaign_contacts using gin (data);

-- Материализация коллекций 1:N. item_id стабилен и переживает пересборку JSON.
create table case_items (
  item_id uuid primary key default gen_random_uuid(),
  campaign_contact_id uuid not null references campaign_contacts(id) on delete cascade,
  collection_key text not null,
  position int not null,
  data jsonb not null,
  provenance jsonb not null default '{}'::jsonb,
  unique (campaign_contact_id, collection_key, position)
);

create index case_items_collection_idx on case_items (campaign_contact_id, collection_key);

create table axis_events (
  id uuid primary key default gen_random_uuid(),
  campaign_contact_id uuid not null references campaign_contacts(id),
  axis text not null check (axis in ('tech', 'business', 'next_action', 'refusal')),
  from_value text,
  to_value text,
  source text not null check (source in ('dialer', 'rule', 'manager', 'system')),
  call_id uuid,
  rule_id text,
  quote text,
  created_at timestamptz not null default now()
);

create index axis_events_contact_idx on axis_events (campaign_contact_id, created_at);

create table calls (
  id uuid primary key default gen_random_uuid(),
  campaign_contact_id uuid not null references campaign_contacts(id),
  campaign_version_id uuid not null references campaign_versions(id),
  direction text not null default 'outbound' check (direction in ('outbound', 'test')),
  provider text not null,
  provider_call_id text,
  from_e164 text,
  to_e164 text,
  state text not null,
  started_at timestamptz,
  answered_at timestamptz,
  ended_at timestamptz,
  hangup_reason text,
  silence_dropped boolean not null default false,
  meta jsonb not null default '{}'::jsonb,
  unique (provider, provider_call_id)
);

alter table campaign_contacts
  add constraint campaign_contacts_last_call_fk
  foreign key (last_call_id) references calls(id);

create table call_events (
  id uuid primary key default gen_random_uuid(),
  call_id uuid not null references calls(id),
  provider_event_id text not null,
  event_type text not null,
  payload jsonb not null,
  received_at timestamptz not null default now(),
  unique (call_id, provider_event_id)
);

create table transcript_segments (
  id bigint generated always as identity primary key,
  call_id uuid not null references calls(id),
  seq int not null,
  speaker text not null check (speaker in ('agent', 'user')),
  text text not null,
  t_start_ms int,
  t_end_ms int,
  interrupted boolean not null default false,
  unique (call_id, seq)
);

create table turn_metrics (
  id bigint generated always as identity primary key,
  call_id uuid not null references calls(id),
  turn_idx int not null,
  vad_endpoint_ms int,
  stt_ms int,
  llm_ttft_ms int,
  tts_ttfb_ms int,
  e2e_ms int,
  barge_in_ms int
);

-- Источник правды очереди. Redis — горячий кэш. После рестарта поднимаем pending и протухшие lease.
create table dial_jobs (
  id uuid primary key default gen_random_uuid(),
  campaign_contact_id uuid not null references campaign_contacts(id),
  not_before timestamptz not null,
  status text not null default 'pending' check (status in ('pending', 'leased', 'done', 'cancelled')),
  reason text not null check (reason in ('initial', 'retry', 'callback')),
  attempt_no int not null,
  locked_by text,
  lease_until timestamptz,
  command_id uuid not null unique,
  created_at timestamptz not null default now()
);

create unique index dial_jobs_one_active
  on dial_jobs (campaign_contact_id)
  where status in ('pending', 'leased');

create index dial_jobs_due_idx on dial_jobs (status, not_before);

create table action_runs (
  id uuid primary key default gen_random_uuid(),
  campaign_contact_id uuid not null references campaign_contacts(id),
  call_id uuid references calls(id),
  action_key text not null,
  idempotency_key text not null unique,
  status text not null check (status in ('pending', 'succeeded', 'failed', 'skipped')),
  request jsonb,
  response jsonb,
  attempts int not null default 0,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table deliveries (
  id uuid primary key default gen_random_uuid(),
  campaign_contact_id uuid not null references campaign_contacts(id),
  call_id uuid references calls(id),
  destination_key text not null,
  idempotency_key text not null unique,
  status text not null check (status in ('pending', 'succeeded', 'failed', 'skipped')),
  payload jsonb not null,
  response_code int,
  attempts int not null default 0,
  created_at timestamptz not null default now()
);

create table import_batches (
  id uuid primary key default gen_random_uuid(),
  campaign_id uuid not null references campaigns(id),
  filename text,
  stats jsonb not null,
  created_at timestamptz not null default now()
);

-- Каталог голосов задаёт администратор. Кампания выбирает voice_key, не API-ключ.
create table voice_catalog (
  voice_key text primary key,
  provider text not null check (provider in ('elevenlabs', 'yandex')),
  provider_voice_id text not null,
  title text not null,
  locale text not null default 'ru-RU',
  notes text not null default ''
);
