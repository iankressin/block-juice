-- Compare both sides with the taker side before interpreting a price or a size.
with {{ brent_pairs(diagnostic=true) }},
{{ brent_grid() }},
audit as (
    select weekend, minute_utc, sum(fill_rows) as fill_rows,
        count(*) filter (where not valid) as invalid_pairs,
        sum(half_size) as half_size, sum(sz) as taker_size, count(*) filter (where valid) as executions
    from pairs
    where minute_utc >= starts_at
    group by weekend, minute_utc
)
select weekend, minute_utc, coalesce(fill_rows, 0) as fill_rows, coalesce(invalid_pairs, 0) as invalid_pairs,
    coalesce(half_size, 0) as half_size, coalesce(taker_size, 0) as taker_size, coalesce(executions, 0) as executions
from minutes left join audit using (weekend, minute_utc)
order by weekend, minute_utc
