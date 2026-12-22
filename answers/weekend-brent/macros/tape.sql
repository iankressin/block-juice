{# Work in UTC without session-local calendar arithmetic. The spare hour belongs only to the early-start check. #}
{% macro brent_pairs(diagnostic=false) %}
calendar(weekend, kind) as (
    values
    {% for item in var('weekends', []) %}
        (date '{{ item.friday }}', '{{ item.kind }}'){{ ',' if not loop.last }}
    {% else %}
        (null::date, null::text)
    {% endfor %}
),
weekends as (
    select weekend, kind,
        {% if var('last_minute_only', false) %}
        weekend + interval '70 hours 59 minutes' as scan_start,
        weekend + interval '70 hours 59 minutes' as starts_at,
        {% else %}
        weekend + interval '22 hours' as scan_start,
        weekend + interval '23 hours' as starts_at,
        {% endif %}
        weekend + interval '71 hours' as ends_at
    from calendar
    {% if var('last_minute_only', false) %}where kind = 'event'{% endif %}
),
fills as (
    select coin, block_number, fill_index, block_timestamp, fill_time, tid, oid, user_address,
        side, is_taker, sz, px, notional,
        count(*) over (partition by block_number, fill_index) as key_uses
    from {{ ref('hypercore_fills') }}
    where {{ in_window('block_number', 'hypercore') }}
        and coin in {{ input_values('tape', 'coins') }}
),
paired as (
    select coin, block_number, tid,
        min(fill_time) as traded_at, min(block_timestamp) as header_time,
        count(*) as fill_rows, sum(sz) / 2 as half_size,
        max(fill_index) filter (where is_taker) as fill_index,
        max(user_address) filter (where is_taker) as taker,
        max(oid) filter (where is_taker) as oid,
        max(side) filter (where is_taker) as side,
        max(sz) filter (where is_taker) as sz,
        max(px) filter (where is_taker) as px,
        max(notional) filter (where is_taker) as quote_value,
        count(*) = 2
            and count(*) filter (where is_taker) = 1
            and count(*) filter (where not is_taker) = 1
            and count(*) filter (where side = 'A') = 1
            and count(*) filter (where side = 'B') = 1
            and min(px) = max(px) and min(sz) = max(sz)
            and min(fill_time) = max(fill_time)
            and count(*) filter (where key_uses = 1 and fill_index is not null and tid is not null
                and user_address is not null and oid is not null and sz > 0 and px > 0
                and block_timestamp = fill_time and notional = px * sz) = 2 as valid
    from fills
    group by coin, block_number, tid
),
-- Validate before the UTC filter, so a bad fill clock cannot move a broken pair out of the answer.
dated as (
    select *, date_trunc('minute', (
        case when valid then traded_at
        {% if diagnostic %}
            else coalesce(header_time, traded_at)
        {% else %}
            else concat('invalid fill pair at block ', block_number, ', trade ', tid)::timestamptz
        {% endif %}
        end at time zone 'UTC'
    )) as minute_utc
    from paired
),
pairs as (
    select w.weekend, w.kind, w.starts_at, w.ends_at, p.*
    from dated p
    join weekends w on p.minute_utc >= w.scan_start and p.minute_utc < w.ends_at
)
{% endmacro %}

{% macro brent_tape() %}
{{ brent_pairs() }},
trades as (
    select weekend, kind, starts_at, ends_at, minute_utc, block_number, fill_index,
        taker, oid, side, sz, px, quote_value
    from pairs
)
{% endmacro %}

{% macro brent_grid() %}
minutes as (
    select weekend, kind, generate_series(starts_at, ends_at - interval '1 minute', interval '1 minute') as minute_utc
    from weekends
)
{% endmacro %}

{% macro brent_peak_minutes() %}
minute_sizes as (
    select weekend, minute_utc, sum(sz) as size
    from trades
    where minute_utc >= starts_at
    group by weekend, minute_utc
),
ranked_minutes as (
    select *, row_number() over (partition by weekend order by size desc, minute_utc) as minute_rank
    from minute_sizes
),
peaks as (
    select * from ranked_minutes where minute_rank <= 3
)
{% endmacro %}

{% macro brent_accounts() %}
{{ brent_tape() }},
{{ brent_peak_minutes() }},
by_taker as (
    select t.weekend, t.taker, sum(t.sz) as size,
        sum(t.sz) filter (where p.minute_rank is not null) as peak_size,
        count(*) as executions, count(p.minute_rank) as peak_executions,
        count(distinct t.oid) as orders, count(distinct t.oid) filter (where p.minute_rank is not null) as peak_orders
    from trades t
    left join peaks p using (weekend, minute_utc)
    where t.minute_utc >= t.starts_at
    group by t.weekend, t.taker
),
accounts as (
    select *,
        row_number() over (partition by weekend order by size desc, taker) as weekend_rank,
        case when peak_size is not null then
            row_number() over (partition by weekend order by peak_size desc nulls last, taker)
        end as peak_rank
    from by_taker
)
{% endmacro %}
