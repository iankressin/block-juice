-- Empty minutes have no traded price. Match order within a block comes from the taker fill index.
with {{ brent_tape() }},
{{ brent_grid() }},
bars as (
    select weekend, minute_utc, sum(sz) as size, count(*) as executions,
        sum(sz) filter (where side = 'B') as buy_size, sum(sz) filter (where side = 'A') as sell_size,
        count(distinct taker) as takers,
        (array_agg(px order by block_number, fill_index))[1] as open,
        max(px) as high, min(px) as low,
        (array_agg(px order by block_number desc, fill_index desc))[1] as close,
        round(sum(quote_value) / sum(sz), 8) as vwap, sum(quote_value) as quote_value
    from trades
    where minute_utc >= starts_at
    group by weekend, minute_utc
)
select weekend, kind, minute_utc,
    coalesce(size, 0) as size, coalesce(executions, 0) as executions,
    coalesce(buy_size, 0) as buy_size, coalesce(sell_size, 0) as sell_size,
    coalesce(takers, 0) as takers, open, high, low, close, vwap, coalesce(quote_value, 0) as quote_value
from minutes left join bars using (weekend, minute_utc)
order by weekend, minute_utc
