-- Working table: days with data per channel in each week (a complete week has 7).
create or replace temp table weekly_coverage as
with channels as (
    select distinct channel
    from fct_campaign_daily
    where event_date between $prev_start and $cur_end
),

days as (
    select
        channel,
        count(distinct event_date) filter (where event_date between $cur_start and $cur_end)
            as days_current,
        count(distinct event_date) filter (where event_date between $prev_start and $prev_end)
            as days_previous
    from fct_campaign_daily
    where event_date between $prev_start and $cur_end
    group by channel
)

select
    c.channel,
    coalesce(d.days_current, 0)   as days_current,
    coalesce(d.days_previous, 0)  as days_previous,
    7                             as days_expected,
    coalesce(d.days_current, 0) < 7 or coalesce(d.days_previous, 0) < 7 as is_incomplete
from channels c
left join days d using (channel)
