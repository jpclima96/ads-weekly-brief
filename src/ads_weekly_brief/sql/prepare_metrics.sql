-- Working table: every metric for the current and previous week, at three levels
-- (total, channel, campaign), with absolute and relative change.
-- Period KPIs are recomputed from the period sums, never averaged from daily ratios.
create or replace temp table weekly_metrics as
with base as (
    select
        case
            when event_date between $cur_start and $cur_end then 'current'
            else 'previous'
        end                                 as period,
        channel,
        campaign_id,
        cast(impressions as double)         as impressions,
        cast(clicks as double)              as clicks,
        cast(spend as double)               as spend,
        cast(conversions as double)         as conversions,
        cast(conversion_value as double)    as conversion_value
    from fct_campaign_daily
    where event_date between $prev_start and $cur_end
),

names as (
    select campaign_id, arg_max(campaign_name, event_date) as campaign_name
    from fct_campaign_daily
    where event_date <= $cur_end
    group by campaign_id
),

agg as (
    select
        case
            when grouping(channel) = 1 then 'total'
            when grouping(campaign_id) = 1 then 'channel'
            else 'campaign'
        end                     as scope_type,
        channel,
        campaign_id,
        period,
        sum(impressions)        as impressions,
        sum(clicks)             as clicks,
        sum(spend)              as spend,
        sum(conversions)        as conversions,
        sum(conversion_value)   as conversion_value
    from base
    group by grouping sets ((period), (period, channel), (period, channel, campaign_id))
),

kpis as (
    select
        *,
        clicks / nullif(impressions, 0)         as ctr,
        spend / nullif(clicks, 0)               as cpc,
        spend / nullif(impressions, 0) * 1000   as cpm,
        spend / nullif(conversions, 0)          as cpa,
        conversion_value / nullif(spend, 0)     as roas,
        conversions / nullif(clicks, 0)         as cvr,
        conversion_value / nullif(conversions, 0) as aov
    from agg
),

long as (
    select scope_type, channel, campaign_id, period, metric, val
    from kpis
    unpivot include nulls (
        val for metric in (impressions, clicks, spend, conversions, conversion_value,
                           ctr, cpc, cpm, cpa, roas, cvr, aov)
    )
),

wide as (
    select
        scope_type,
        channel,
        campaign_id,
        metric,
        max(val) filter (where period = 'current')  as current_value,
        max(val) filter (where period = 'previous') as previous_value
    from long
    group by scope_type, channel, campaign_id, metric
),

-- A campaign without rows in a week spent nothing that week: additive metrics become 0.
filled as (
    select
        scope_type,
        channel,
        campaign_id,
        metric,
        case
            when metric in ('impressions', 'clicks', 'spend', 'conversions', 'conversion_value')
                then coalesce(current_value, 0)
            else current_value
        end as current_value,
        case
            when metric in ('impressions', 'clicks', 'spend', 'conversions', 'conversion_value')
                then coalesce(previous_value, 0)
            else previous_value
        end as previous_value
    from wide
)

select
    f.scope_type,
    f.channel,
    f.campaign_id,
    n.campaign_name,
    f.metric,
    f.current_value,
    f.previous_value,
    f.current_value - f.previous_value                              as delta_abs,
    (f.current_value - f.previous_value) / nullif(abs(f.previous_value), 0) as delta_pct
from filled f
left join names n on f.campaign_id = n.campaign_id
