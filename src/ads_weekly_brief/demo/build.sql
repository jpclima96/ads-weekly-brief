-- Builds the two marts this project reads, with the same columns, types and KPI
-- formulas as Framework-Meta-Ads (dbt/models/marts/*.sql). Raw tables are dropped at the end.

create or replace table fct_campaign_daily as
with aggregated as (
    select
        date               as event_date,
        channel,
        account_id,
        campaign_id,
        campaign_name,
        sum(impressions)      as impressions,
        sum(clicks)           as clicks,
        sum(spend)            as spend,
        sum(conversions)      as conversions,
        sum(conversion_value) as conversion_value
    from demo_raw_ads
    group by 1, 2, 3, 4, 5
)
select
    *,
    spend / nullif(clicks, 0)              as cpc,
    clicks / nullif(impressions, 0)        as ctr,
    spend / nullif(impressions, 0) * 1000  as cpm,
    spend / nullif(conversions, 0)         as cpa,
    conversion_value / nullif(spend, 0)    as roas
from aggregated;

create or replace table fct_conversion_reconciliation as
with platform as (
    select
        date                  as event_date,
        channel,
        sum(conversions)      as platform_conversions,
        sum(conversion_value) as platform_value
    from demo_raw_ads
    group by 1, 2
),

server as (
    select
        date                                     as event_date,
        channel,
        cast(sum(server_conversions) as bigint)  as server_conversions,
        sum(server_value)                        as server_value
    from demo_raw_server_daily
    group by 1, 2
)

select
    coalesce(p.event_date, s.event_date)          as event_date,
    coalesce(p.channel, s.channel)                as channel,
    coalesce(p.platform_conversions, 0)           as platform_conversions,
    coalesce(s.server_conversions, 0)             as server_conversions,
    coalesce(p.platform_value, 0)                 as platform_value,
    coalesce(s.server_value, 0)                   as server_value,
    coalesce(s.server_conversions, 0) / nullif(p.platform_conversions, 0)
                                                  as server_capture_rate
from platform p
full outer join server s
    on p.event_date = s.event_date
   and p.channel = s.channel;

drop table demo_raw_ads;
drop table demo_raw_server_daily;
