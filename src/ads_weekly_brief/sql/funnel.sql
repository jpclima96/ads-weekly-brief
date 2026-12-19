-- Funnel breakdown for one scope (total, a channel or a campaign), current vs previous week.
-- is_main_driver marks the funnel component (impressions, CTR, CPC, conversion rate,
-- average order value) with the largest absolute relative change.
with scoped as (
    select *
    from weekly_metrics
    where scope_type = $scope_type
      and (cast($channel as varchar) is null or channel = $channel)
      and (cast($campaign_id as varchar) is null or campaign_id = $campaign_id)
      and metric in ('impressions', 'ctr', 'clicks', 'cpc', 'spend', 'cvr',
                     'conversions', 'aov', 'conversion_value', 'cpa', 'roas')
),

driver as (
    select arg_max(metric, abs(delta_pct)) as main_driver
    from scoped
    where metric in ('impressions', 'ctr', 'cpc', 'cvr', 'aov')
      and delta_pct is not null
)

select
    s.channel,
    s.campaign_id,
    s.campaign_name,
    s.metric,
    s.current_value,
    s.previous_value,
    s.delta_abs,
    s.delta_pct,
    coalesce(s.metric = d.main_driver, false) as is_main_driver
from scoped s
cross join driver d
order by list_position(['impressions', 'ctr', 'clicks', 'cpc', 'spend', 'cvr',
                        'conversions', 'aov', 'conversion_value', 'cpa', 'roas'], s.metric)
