-- Staged paid invoices (USD only for this demo).
DROP VIEW IF EXISTS stg_invoices;
CREATE VIEW stg_invoices AS
SELECT
    invoice_id,
    customer_name,
    domain,
    amount,
    paid_at,
    SUBSTR(paid_at, 1, 7) AS paid_month
FROM raw_invoices
WHERE currency = 'usd';
