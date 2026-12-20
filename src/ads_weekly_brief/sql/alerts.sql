-- Alert rules. Every threshold comes in as a parameter; every comparison happens here.
-- A triggered alert must appear in the report's alert section (enforced by the validator).
with campaign_spend as (
    select campaign_id, current_value as spend_current
    from weekly_metrics
    where scope_type = 'campaign' and metric = 'spend'
),

campaign_conv as (
    select campaign_id, current_value as conversions_current
    from weekly_metrics
    where scope_type = 'campaign' and metric = 'conversions'
),

alerts as (
    select
        'reconciliation_gap'           as alert_type,
        1                              as severity,
        channel,
        cast(null as varchar)          as campaign_id,
        cast(null as varchar)          as campaign_name,
        'capture_rate'                 as metric,
        capture_current                as current_value,
        capture_previous               as previous_value,
        capture_delta                  as delta_abs,
        cast(null as double)           as delta_pct,
        cast($min_capture_rate as double) as threshold
    from weekly_reconciliation
    where is_low_capture or is_capture_drop

    union all

    select
        'incomplete_data', 1, channel, null, null, 'days_with_data',
        cast(days_current as double), cast(days_previous as double), null, null,
        cast(days_expected as double)
    from weekly_coverage
    where is_incomplete

    union all

    select
        'cpa_spike', 2, w.channel, w.campaign_id, w.campaign_name, 'cpa',
        w.current_value, w.previous_value, w.delta_abs, w.delta_pct,
        cast($cpa_increase as double)
    from weekly_metrics w
    join campaign_spend s using (campaign_id)
    where w.scope_type = 'campaign'
      and w.metric = 'cpa'
      and w.delta_pct >= $cpa_increase
      and s.spend_current >= $min_spend

    union all

    select
        'spend_spike', 2, channel, campaign_id, campaign_name, 'spend',
        current_value, previous_value, delta_abs, delta_pct,
        cast($spend_increase as double)
    from weekly_metrics
    where scope_type = 'campaign'
      and metric = 'spend'
      and delta_pct >= $spend_increase
      and current_value >= $min_spend

    union all

    select
        'spend_without_conversions', 2, w.channel, w.campaign_id, w.campaign_name, 'spend',
        w.current_value, w.previous_value, w.delta_abs, w.delta_pct,
        cast($min_spend as double)
    from weekly_metrics w
    join campaign_conv c using (campaign_id)
    where w.scope_type = 'campaign'
      and w.metric = 'spend'
      and w.current_value >= $min_spend
      and c.conversions_current = 0
)

select *
from alerts
order by severity, alert_type, channel, campaign_id
