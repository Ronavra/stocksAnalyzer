-- Read-only regression cases for the immutable weekly decision function.
-- These fixtures never publish predictions or touch live cohorts.
select case_name, expected_status, decision->>'status' actual_status,
  (decision->>'status'=expected_status) passed
from (values
 ('regular_sunday','due',public.recommendation_weekly_decision('2026-12-04','2026-12-06','2026-11-29',array['2026-12-04']::date[])),
 ('missed_sunday_monday','due',public.recommendation_weekly_decision('2026-12-04','2026-12-07','2026-11-29',array['2026-12-04']::date[])),
 ('same_week_already_published','not_due',public.recommendation_weekly_decision('2026-12-04','2026-12-07','2026-12-06',array['2026-12-04']::date[])),
 ('no_tuesday_backfill','not_due',public.recommendation_weekly_decision('2026-12-04','2026-12-08','2026-11-29',array['2026-12-04']::date[])),
 ('reject_stale_market_date','market_session_unavailable',public.recommendation_weekly_decision('2026-12-03','2026-12-07','2026-11-29',array['2026-12-04']::date[])),
 ('reject_monday_signal','market_session_unavailable',public.recommendation_weekly_decision('2026-12-07','2026-12-07','2026-11-29',array['2026-12-07']::date[])),
 ('friday_holiday_thursday_close','due',public.recommendation_weekly_decision('2026-12-03','2026-12-07','2026-11-29',array['2026-12-03']::date[]))
) t(case_name,expected_status,decision);
