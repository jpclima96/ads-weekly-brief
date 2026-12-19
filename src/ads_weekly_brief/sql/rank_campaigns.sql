-- Campaigns ranked by the absolute week-over-week change of one metric.
-- $direction = 'up' keeps only increases (largest first); 'down' only decreases.
select
    channel,
    campaign_id,
    campaign_name,
    metric,
    current_value,
    previous_value,
    delta_abs,
    delta_pct
from weekly_metrics
where scope_type = 'campaign'
  and metric = $metric
  and (cast($channel as varchar) is null or channel = $channel)
  and (
        ($direction = 'up' and delta_abs > 0)
     or ($direction = 'down' and delta_abs < 0)
  )
order by
    case when $direction = 'up' then delta_abs else -delta_abs end desc,
    campaign_id
limit $limit
