-- A taker active only outside the peaks has no peak rank.
with {{ brent_accounts() }}
select weekend, weekend_rank, peak_rank, size, coalesce(peak_size, 0) as peak_size,
    executions, peak_executions, orders, peak_orders
from accounts
order by weekend, weekend_rank
