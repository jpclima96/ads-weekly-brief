-- Week overview: total and per channel, current vs previous week, all core metrics.
select
    scope_type,
    coalesce(channel, 'total') as scope,
    metric,
    current_value,
    previous_value,
    delta_abs,
    delta_pct
from weekly_metrics
where scope_type in ('total', 'channel')
  and metric in ('spend', 'conversions', 'conversion_value', 'cpa', 'roas',
                 'ctr', 'cpc', 'cpm', 'clicks', 'impressions')
order by
    case scope_type when 'total' then 0 else 1 end,
    channel,
    list_position(['spend', 'conversions', 'conversion_value', 'cpa', 'roas',
                   'ctr', 'cpc', 'cpm', 'clicks', 'impressions'], metric)
