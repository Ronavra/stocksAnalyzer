-- Forward-only, paper-only daily research experiment.
-- There is no broker, execution or recommendation publication integration.
-- A close date can be frozen ONCE, preserving the original decision to
-- avoid survivorship/look-ahead from subsequent restatements.
create table if not exists public.daily_shadow_cohorts (
  signal_date date primary key,
  captured_at timestamptz not null default now(),
  policy_version text not null,
  ranker_version text not null,
  status text not null default 'paper_only',
  picks jsonb not null,
  metadata jsonb not null default '{}'::jsonb,
  constraint daily_shadow_status check (status = 'paper_only'),
  constraint daily_shadow_five_max check (
    jsonb_typeof(picks) = 'array' and jsonb_array_length(picks) <= 5
  )
);
alter table public.daily_shadow_cohorts enable row level security;
revoke all on public.daily_shadow_cohorts from public, anon, authenticated, service_role;
grant select, insert on public.daily_shadow_cohorts to service_role;
comment on table public.daily_shadow_cohorts is
'Non-trading, immutable research observations for comparing daily vs weekly cadence after a forward evaluation window. Not production recommendations.';
