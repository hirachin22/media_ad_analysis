-- Performance indexes for dim.media_bucket_rule used by refresh_bucketed_mart.sql
-- LATERAL JOINs in that script filter by (source_domain, match_field) and then
-- evaluate match_type/match_value per candidate row. The existing active index
-- only covers (source_domain, is_active, priority), leaving match_field as a
-- heap-level Filter, which causes 48万行×数十件の再評価を生む。
-- Adding a partial index with match_field as a leading key lets the LATERAL
-- subquery use an index condition on (source_domain, match_field) directly.

CREATE INDEX IF NOT EXISTS ix_media_bucket_rule_field
    ON dim.media_bucket_rule (source_domain, match_field, priority, rule_id)
    WHERE is_active;

-- Keep table stats fresh so the planner uses the new index.
ANALYZE dim.media_bucket_rule;
ANALYZE raw.applicant_raw;
ANALYZE raw.ad_cost_raw;
