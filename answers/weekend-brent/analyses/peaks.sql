-- One anonymous taker in one of the weekend's three largest minutes. Rank stays fixed across those minutes.
with {{ brent_accounts() }}
select t.weekend, t.minute_utc, p.minute_rank, a.peak_rank, a.weekend_rank,
    sum(t.sz) as size, coalesce(sum(t.sz) filter (where t.side = 'B'), 0) as buy_size,
    coalesce(sum(t.sz) filter (where t.side = 'A'), 0) as sell_size,
    count(distinct t.oid) as orders, count(*) as executions, count(distinct t.block_number) as blocks,
    round(100 * sum(t.sz) / p.size, 2) as minute_pct
from trades t
join peaks p using (weekend, minute_utc)
join accounts a using (weekend, taker)
group by t.weekend, t.minute_utc, p.minute_rank, p.size, a.peak_rank, a.weekend_rank
order by t.weekend, t.minute_utc, a.peak_rank
