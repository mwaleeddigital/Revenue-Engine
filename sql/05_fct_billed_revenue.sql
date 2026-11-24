-- Monthly billed revenue from paid invoices.
DROP VIEW IF EXISTS fct_billed_revenue_monthly;
CREATE VIEW fct_billed_revenue_monthly AS
SELECT
    paid_month                 AS month,
    COUNT(*)                   AS invoices,
    COUNT(DISTINCT domain)     AS paying_customers,
    SUM(amount)                AS billed_revenue
FROM stg_invoices
GROUP BY paid_month;

-- Bookings vs billed revenue, month by month (the reconciliation finance asks for).
DROP VIEW IF EXISTS fct_revenue_reconciliation;
CREATE VIEW fct_revenue_reconciliation AS
WITH months AS (
    SELECT month FROM fct_bookings_monthly
    UNION
    SELECT month FROM fct_billed_revenue_monthly
)
SELECT
    m.month,
    COALESCE(b.bookings, 0)        AS bookings,
    COALESCE(r.billed_revenue, 0)  AS billed_revenue
FROM months m
LEFT JOIN fct_bookings_monthly       b ON b.month = m.month
LEFT JOIN fct_billed_revenue_monthly r ON r.month = m.month;
