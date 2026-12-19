-- Campaigns with any row in the current or previous week.
select distinct channel, campaign_id, campaign_name
from weekly_metrics
where scope_type = 'campaign'
order by campaign_id
