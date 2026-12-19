-- Working table: server-side capture of conversions per channel, current vs previous week.
-- capture_rate = server-side conversions / platform conversions, from the weekly sums.
-- Days without server-side data are outside the logging window: no capture rate then.
-- Alert flags compare against the thresholds passed as parameters.
create or replace temp table weekly_reconciliation as
with weekly as (
    select
        channel,
        case
            when event_date between $cur_start and $cur_end then 'current'
            else 'previous'
        end                                                  as period,
        sum(platform_conversions)                            as platform_conversions,
        sum(cast(server_conversions as double))              as server_conversions,
        count(*) filter (where server_conversions > 0)       as days_with_server_data
    from fct_conversion_reconciliation
    where event_date between $prev_start and $cur_end
    group by 1, 2
),

wide as (
    select
        channel,
        max(platform_conversions) filter (where period = 'current')   as platform_current,
        max(platform_conversions) filter (where period = 'previous')  as platform_previous,
        max(server_conversions) filter (where period = 'current')     as server_current,
        max(server_conversions) filter (where period = 'previous')    as server_previous,
        coalesce(max(days_with_server_data) filter (where period = 'current'), 0)
                                                                      as server_days_current,
        coalesce(max(days_with_server_data) filter (where period = 'previous'), 0)
                                                                      as server_days_previous
    from weekly
    group by channel
),

rates as (
    select
        *,
        case when server_days_current > 0
            then server_current / nullif(platform_current, 0) end    as capture_current,
        case when server_days_previous > 0
            then server_previous / nullif(platform_previous, 0) end  as capture_previous
    from wide
)

select
    *,
    capture_current - capture_previous                               as capture_delta,
    coalesce(capture_current < $min_capture_rate, false)             as is_low_capture,
    coalesce(capture_current - capture_previous <= -$capture_drop, false) as is_capture_drop
from rates
