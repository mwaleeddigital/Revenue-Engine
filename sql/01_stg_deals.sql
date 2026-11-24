-- Staged deals: one row per deal with clean types and month buckets.
DROP VIEW IF EXISTS stg_deals;
CREATE VIEW stg_deals AS
SELECT
    deal_id,
    company,
    domain,
    stage,
    COALESCE(amount, 0)                                   AS amount,
    owner_email,
    created_at,
    closed_at,
    SUBSTR(created_at, 1, 7)                              AS created_month,
    SUBSTR(closed_at, 1, 7)                               AS closed_month,
    CASE WHEN stage = 'closedwon'  THEN 1 ELSE 0 END      AS is_won,
    CASE WHEN stage = 'closedlost' THEN 1 ELSE 0 END      AS is_lost,
    CASE WHEN stage NOT IN ('closedwon', 'closedlost') THEN 1 ELSE 0 END AS is_open
FROM raw_deals;
