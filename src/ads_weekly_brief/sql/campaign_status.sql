-- Campaigns that started, stopped, or spent at least $min_spend without any conversion
-- in the current week.
with spend as (
    select channel, campaign_id, campaign_name,
           current_value  as spend_current,
           previous_value as spend_previous
    from weekly_metrics
    where scope_type = 'campaign' and metric = 'spend'
),

conv as (
    select campaign_id, current_value as conversions_current
    from weekly_metrics
    where scope_type = 'campaign' and metric = 'conversions'
),

classified as (
    select
        s.*,
        c.conversions_current,
        case
            when s.spend_previous = 0 and s.spend_current > 0 then 'new'
            when s.spend_previous > 0 and s.spend_current = 0 then 'stopped'
            when s.spend_current >= $min_spend and c.conversions_current = 0
                then 'spend_without_conversions'
        end as status
    from spend s
    join conv c using (campaign_id)
)

select *
from classified
where status is not null
order by status, campaign_id
