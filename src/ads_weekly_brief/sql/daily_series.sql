-- Daily values of one metric over the two weeks, for the total, a channel or a campaign.
-- Ratios are recomputed from the daily sums of the selected scope.
with daily as (
    select
        event_date,
        sum(cast(impressions as double))       as impressions,
        sum(cast(clicks as double))            as clicks,
        sum(spend)                             as spend,
        sum(conversions)                       as conversions,
        sum(conversion_value)                  as conversion_value
    from fct_campaign_daily
    where event_date between $prev_start and $cur_end
      and (cast($channel as varchar) is null or channel = $channel)
      and (cast($campaign_id as varchar) is null or campaign_id = $campaign_id)
    group by event_date
)

select
    event_date,
    case when event_date >= $cur_start then 'current' else 'previous' end as period,
    case $metric
        when 'impressions'      then impressions
        when 'clicks'           then clicks
        when 'spend'            then spend
        when 'conversions'      then conversions
        when 'conversion_value' then conversion_value
        when 'ctr'              then clicks / nullif(impressions, 0)
        when 'cpc'              then spend / nullif(clicks, 0)
        when 'cpm'              then spend / nullif(impressions, 0) * 1000
        when 'cpa'              then spend / nullif(conversions, 0)
        when 'roas'             then conversion_value / nullif(spend, 0)
        when 'cvr'              then conversions / nullif(clicks, 0)
        when 'aov'              then conversion_value / nullif(conversions, 0)
    end as value
from daily
order by event_date
