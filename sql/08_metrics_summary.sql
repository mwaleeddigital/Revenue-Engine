-- Headline KPIs, one row.
DROP VIEW IF EXISTS metrics_summary;
CREATE VIEW metrics_summary AS
SELECT
    (SELECT COALESCE(SUM(amount), 0) FROM stg_deals WHERE is_open = 1)  AS open_pipeline,
    (SELECT COUNT(*) FROM stg_deals WHERE is_open = 1)                  AS open_deals,
    (SELECT COALESCE(SUM(amount), 0) FROM stg_deals WHERE is_won = 1)   AS total_bookings,
    (SELECT COALESCE(SUM(amount), 0) FROM stg_invoices)                 AS total_billed,
    (SELECT CASE WHEN SUM(is_won) + SUM(is_lost) = 0 THEN NULL
            ELSE ROUND(1.0 * SUM(is_won) / (SUM(is_won) + SUM(is_lost)), 3) END
       FROM stg_deals)                                                  AS win_rate,
    (SELECT ROUND(AVG(amount), 0) FROM stg_deals WHERE is_won = 1)      AS avg_deal_size,
    (SELECT COUNT(*) FROM raw_leads)                                    AS leads_processed;
