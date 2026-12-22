-- Share of executed size in the three busiest minutes of the event weekend.
with {{ brent_tape() }},
{{ brent_peak_minutes() }}
select round(100 * sum(size) filter (where minute_rank <= 3) / nullif(sum(size), 0), 2) as peak_size_pct
from ranked_minutes
join weekends using (weekend)
where kind = 'event'
