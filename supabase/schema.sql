-- Ultron Shorts OS v2 — Supabase Schema & Storage Setup
-- Run once in your Supabase SQL Editor.

create table if not exists public.runs (
  run_id text primary key,
  channel_id text not null default 'UCn2_fCacaM4v8gK5wHChBQQ',
  topic text not null,
  angle text,
  visual_mode text default 'animated_story',
  format_mode text,
  pillar text,
  arc_id text,
  episode_number integer,
  status text not null default 'generated',
  winner text,
  winner_score numeric,
  meta jsonb,
  decision jsonb,
  publish_result jsonb,
  video_urls jsonb default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- Safe migrations for existing deployments
alter table public.runs add column if not exists format_mode text;
alter table public.runs add column if not exists pillar text;
alter table public.runs add column if not exists arc_id text;
alter table public.runs add column if not exists episode_number integer;

create table if not exists public.trends (
  trend_key text primary key,
  channel_id text not null default 'UCn2_fCacaM4v8gK5wHChBQQ',
  title text not null,
  source text not null,
  url text default '',
  score integer not null default 0,
  captured_at timestamptz not null default now()
);

create table if not exists public.agent_logs (
  id bigint generated always as identity primary key,
  agent text not null,
  status text not null,
  message text not null,
  run_id text,
  created_at timestamptz not null default now()
);

create table if not exists public.quota_snapshots (
  day_key text primary key,
  daily_limit integer not null default 10000,
  units_used integer not null default 0,
  uploads integer not null default 0,
  events jsonb default '[]'::jsonb,
  analytics jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.studio_state (
  key text primary key,
  value jsonb not null,
  updated_at timestamptz not null default now()
);

-- Enable Realtime on agent_logs for live Mission Control ticker (idempotent)
do $$
begin
  alter publication supabase_realtime add table public.agent_logs;
exception
  when duplicate_object then null;
end $$;

-- Public read policies (writes happen via service_role from Python / GitHub Actions)
alter table public.runs enable row level security;
alter table public.trends enable row level security;
alter table public.agent_logs enable row level security;
alter table public.quota_snapshots enable row level security;
alter table public.studio_state enable row level security;

drop policy if exists "Allow public read runs" on public.runs;
drop policy if exists "Allow public read trends" on public.trends;
drop policy if exists "Allow public read agent_logs" on public.agent_logs;
drop policy if exists "Allow public read quota_snapshots" on public.quota_snapshots;
drop policy if exists "Allow public read studio_state" on public.studio_state;

create policy "Allow public read runs" on public.runs for select using (true);
create policy "Allow public read trends" on public.trends for select using (true);
create policy "Allow public read agent_logs" on public.agent_logs for select using (true);
create policy "Allow public read quota_snapshots" on public.quota_snapshots for select using (true);
create policy "Allow public read studio_state" on public.studio_state for select using (true);

-- Storage bucket for videos & cached cartoon frames
insert into storage.buckets (id, name, public)
values ('ultron-media', 'ultron-media', true)
on conflict (id) do nothing;

drop policy if exists "Public read ultron-media" on storage.objects;
create policy "Public read ultron-media"
  on storage.objects for select
  using (bucket_id = 'ultron-media');
