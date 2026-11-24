-- Outbound A/B experiment results by variant.
DROP VIEW IF EXISTS fct_outbound_ab;
CREATE VIEW fct_outbound_ab AS
SELECT
    variant,
    SUM(sent)            AS sent,
    SUM(replied)         AS replies,
    SUM(meeting_booked)  AS meetings,
    ROUND(1.0 * SUM(replied) / SUM(sent), 4)        AS reply_rate,
    ROUND(1.0 * SUM(meeting_booked) / SUM(sent), 4) AS meeting_rate
FROM raw_outbound_events
GROUP BY variant;
