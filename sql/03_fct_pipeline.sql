-- Open pipeline by stage, ordered by funnel position.
DROP VIEW IF EXISTS fct_pipeline_by_stage;
CREATE VIEW fct_pipeline_by_stage AS
SELECT
    stage,
    CASE stage
        WHEN 'appointmentscheduled'  THEN 1
        WHEN 'qualifiedtobuy'        THEN 2
        WHEN 'presentationscheduled' THEN 3
        WHEN 'decisionmakerboughtin' THEN 4
        WHEN 'contractsent'          THEN 5
    END                     AS stage_order,
    COUNT(*)                AS deals,
    SUM(amount)             AS pipeline_amount
FROM stg_deals
WHERE is_open = 1
GROUP BY stage;

-- Open pipeline and won bookings per owner.
DROP VIEW IF EXISTS fct_owner_scorecard;
CREATE VIEW fct_owner_scorecard AS
SELECT
    COALESCE(NULLIF(owner_email, ''), 'unassigned')        AS owner_email,
    SUM(is_open)                                           AS open_deals,
    SUM(CASE WHEN is_open = 1 THEN amount ELSE 0 END)      AS open_pipeline,
    SUM(is_won)                                            AS won_deals,
    SUM(CASE WHEN is_won = 1 THEN amount ELSE 0 END)       AS bookings,
    CASE WHEN SUM(is_won) + SUM(is_lost) = 0 THEN NULL
         ELSE ROUND(1.0 * SUM(is_won) / (SUM(is_won) + SUM(is_lost)), 3) END AS win_rate
FROM stg_deals
GROUP BY 1;
