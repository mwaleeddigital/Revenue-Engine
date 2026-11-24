-- Monthly bookings (closed-won deal value by close month).
DROP VIEW IF EXISTS fct_bookings_monthly;
CREATE VIEW fct_bookings_monthly AS
SELECT
    closed_month  AS month,
    COUNT(*)      AS won_deals,
    SUM(amount)   AS bookings
FROM stg_deals
WHERE is_won = 1 AND closed_month IS NOT NULL
GROUP BY closed_month;
