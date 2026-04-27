-- Convert stg.* and mart.* tables to UNLOGGED to eliminate WAL overhead
-- during refresh_bucketed_mart.sql. These tables are fully rebuilt from
-- raw.* each time (TRUNCATE + INSERT), so they can be regenerated after
-- any crash; there is no need to pay WAL cost for them.
--
-- Preconditions:
--  - Any running refresh must be finished (this takes ACCESS EXCLUSIVE lock).
--  - Streaming replication: unlogged tables are not replicated. OK here.
--
-- After running this once, subsequent refreshes benefit automatically.

ALTER TABLE stg.applicant_bucketed SET UNLOGGED;
ALTER TABLE stg.ad_cost_bucketed SET UNLOGGED;
ALTER TABLE mart.applicant_monthly SET UNLOGGED;
ALTER TABLE mart.ad_cost_monthly SET UNLOGGED;
ALTER TABLE mart.applicant_ad_cost_monthly SET UNLOGGED;
