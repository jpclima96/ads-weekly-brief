-- Server-side conversion capture per channel, current vs previous week, with alert flags.
select *
from weekly_reconciliation
order by channel
