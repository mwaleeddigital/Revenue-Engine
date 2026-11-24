-- Lead funnel for leads processed by the engine.
DROP VIEW IF EXISTS fct_lead_funnel;
CREATE VIEW fct_lead_funnel AS
SELECT 1 AS step, 'Leads processed' AS label, COUNT(*) AS n FROM raw_leads
UNION ALL
SELECT 2, 'MQL (tier A or B)', COUNT(*) FROM raw_leads WHERE tier IN ('A', 'B')
UNION ALL
SELECT 3, 'SQL (tier A)', COUNT(*) FROM raw_leads WHERE tier = 'A'
UNION ALL
SELECT 4, 'Deal opened', COUNT(DISTINCT crm_deal_id) FROM raw_leads WHERE crm_deal_id <> ''
UNION ALL
SELECT 5, 'Closed won', COUNT(DISTINCT l.crm_deal_id)
FROM raw_leads l JOIN stg_deals d ON d.deal_id = l.crm_deal_id
WHERE d.is_won = 1;

-- Score distribution and routing mix.
DROP VIEW IF EXISTS fct_lead_tiers;
CREATE VIEW fct_lead_tiers AS
SELECT tier, routing_rule, owner_key, COUNT(*) AS leads, ROUND(AVG(score), 1) AS avg_score
FROM raw_leads
GROUP BY tier, routing_rule, owner_key;
