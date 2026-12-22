-- Exclude the mixed publication minute. Match the surrounding clocks on the three control weekends.
with {{ brent_accounts() }},
reports(report_utc) as (
    values
    {% for posted in var('report_times', []) %}
        (timestamp '{{ posted | replace("'", "''") }}'){{ ',' if not loop.last }}
    {% else %}
        (null::timestamp)
    {% endfor %}
),
anchors as (
    select distinct report_utc, date_trunc('minute', report_utc) - weekend::timestamp as elapsed
    from reports join weekends on kind = 'event'
        and report_utc >= starts_at + interval '30 minutes'
        and date_trunc('minute', report_utc) + interval '31 minutes' <= ends_at
),
clock as (
    select weekend, kind, report_utc, omit_n, slot,
        weekend + elapsed + (5 * slot + case when slot >= 0 then 1 else 0 end) * interval '1 minute' as bar_utc
    from weekends cross join anchors
    cross join generate_series(-6, 5) as slots(slot)
    cross join (values (0), (5)) omissions(omit_n)
    where kind in ('event', 'control')
),
eligible as (
    select t.*, a.weekend_rank
    from trades t join accounts a using (weekend, taker)
),
bars as (
    select c.weekend, c.kind, c.report_utc, c.omit_n, c.slot, c.bar_utc,
        coalesce(sum(t.sz), 0) as size, sum(t.quote_value) as quote_value, count(t.sz) as executions,
        count(distinct t.minute_utc) as active_minutes, count(distinct t.taker) as takers
    from clock c cross join generate_series(0, 4) as offsets(m)
    left join eligible t on c.weekend = t.weekend and t.weekend_rank > c.omit_n
        and t.minute_utc = c.bar_utc + m * interval '1 minute'
    group by c.weekend, c.kind, c.report_utc, c.omit_n, c.slot, c.bar_utc
),
prior as (
    select report_utc, omit_n, count(quote_value) as prior_bars,
        case when count(quote_value) = 6 then sum(quote_value) / sum(size) end as prior_vwap
    from bars where kind = 'event' and slot < 0
    group by report_utc, omit_n
),
controls as (
    select report_utc, omit_n, slot,
        percentile_disc(0.5) within group (order by size) as control_size,
        percentile_disc(0.5) within group (order by takers) as control_takers
    from bars where kind = 'control' and slot >= 0
    group by report_utc, omit_n, slot
)
select report_utc, omit_n, bar_utc, size, executions, active_minutes, takers,
    round(quote_value / nullif(size, 0), 8) as vwap, prior_bars, round(prior_vwap, 8) as prior_30m_vwap,
    round(10000 * (quote_value / nullif(size, 0) / prior_vwap - 1), 4) as move_bps,
    control_size, control_takers
from bars join prior using (report_utc, omit_n)
left join controls using (report_utc, omit_n, slot)
where kind = 'event' and slot >= 0
order by report_utc, omit_n, bar_utc
