-- Week boundaries.
-- Current week: the 7 days ending on $week_ending or, when it is NULL, on the last Sunday
-- on or before the most recent date in the data. Previous week: the 7 days before it.
with bounds as (
    select
        min(event_date) as data_min_date,
        max(event_date) as data_max_date
    from fct_campaign_daily
),

anchor as (
    select
        *,
        coalesce(
            cast($week_ending as date),
            data_max_date - cast(isodow(data_max_date) % 7 as integer)
        ) as current_end
    from bounds
)

select
    current_end - 6  as current_start,
    current_end,
    current_end - 13 as previous_start,
    current_end - 7  as previous_end,
    data_min_date,
    data_max_date
from anchor
