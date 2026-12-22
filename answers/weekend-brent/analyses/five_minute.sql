-- Compare like UTC clocks with and without the five largest weekend takers.
-- An empty bar breaks a run of populated bars. Its price stays null.
with {{ brent_accounts() }},
clock as (
    select weekend, kind, omit_n,
        generate_series(starts_at, ends_at - interval '5 minutes', interval '5 minutes') as bar_utc
    from weekends cross join (values (0), (5)) omissions(omit_n)
),
activity as (
    select t.weekend, omit_n, date_bin(interval '5 minutes', t.minute_utc, t.starts_at) as bar_utc,
        sum(t.sz) as size, sum(t.quote_value) as quote_value, count(*) as executions,
        count(distinct t.taker) as takers
    from trades t join accounts a using (weekend, taker)
    cross join (values (0), (5)) omissions(omit_n)
    where t.minute_utc >= t.starts_at and a.weekend_rank > omit_n
    group by t.weekend, omit_n, bar_utc
),
bars as (
    select weekend, kind, bar_utc, bar_utc - weekend::timestamp as elapsed, omit_n,
        coalesce(size, 0) as size, coalesce(executions, 0) as executions, coalesce(takers, 0) as takers,
        round(quote_value / size, 8) as vwap,
        case when count(size) over prior = 6 then
            round(sum(quote_value) over prior / sum(size) over prior, 8)
        end as prior_30m_vwap,
        count(size) over prior as prior_bars
    from clock left join activity using (weekend, omit_n, bar_utc)
    window prior as (partition by weekend, omit_n order by bar_utc rows between 6 preceding and 1 preceding)
),
controls as (
    select elapsed, omit_n,
        percentile_disc(0.5) within group (order by size) as control_size,
        percentile_disc(0.5) within group (order by takers) as control_takers
    from bars
    where kind = 'control'
    group by elapsed, omit_n
)
select weekend, kind, bar_utc, omit_n, size, executions, takers, vwap,
    prior_30m_vwap, prior_bars, control_size, control_takers
from bars left join controls using (elapsed, omit_n)
order by weekend, bar_utc, omit_n
