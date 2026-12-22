-- Freeze both the bucket ranks and the taker ranks before removing any trades.
-- Compare the original buckets and the new top three against the same reduced total.
with {{ brent_tape() }},
buckets as (
    select weekend, starts_at, ends_at, taker, bucket_minutes,
        date_bin(bucket_minutes * interval '1 minute', minute_utc, starts_at) as bucket,
        sum(sz) as size, sum(quote_value) as quote_value, count(*) as executions
    from trades
    cross join (values (1), (5), (15)) widths(bucket_minutes)
    {% if var('last_minute_only', false) %}where bucket_minutes = 1{% endif %}
    group by weekend, starts_at, ends_at, taker, bucket_minutes, bucket
),
amounts as (
    select weekend, bucket_minutes, cutoff, metric, bucket, taker, amount
    from buckets
    cross join lateral (values
        ('main', starts_at, ends_at),
        ('early_start', starts_at - interval '1 hour', ends_at),
        ('early_end', starts_at, ends_at - interval '15 minutes')
    ) bounds(cutoff, first_minute, past_last)
    cross join lateral (values
        ('size', size), ('quote_value', quote_value), ('executions', executions)
    ) measures(metric, amount)
    where bucket >= first_minute and bucket < past_last
        {% if var('last_minute_only', false) %}and cutoff = 'main'{% endif %}
),
by_bucket as (
    select *, sum(amount) over (partition by weekend, bucket_minutes, cutoff, metric, bucket) as total
    from amounts
),
original as (
    -- All takers in one bucket share its rank. Carry that rank into the exclusions.
    select *,
        dense_rank() over (
            partition by weekend, bucket_minutes, cutoff, metric order by total desc, bucket
        ) as original_rank
    from by_bucket
),
ranked as (
    select weekend, bucket_minutes, cutoff, metric, taker,
        row_number() over (w order by sum(amount) desc, taker) as weekend_rank,
        -- A taker with no trades in a peak stays in the tape even if fewer than five traded in the peaks.
        case when min(original_rank) <= 3 then
            row_number() over (w order by sum(amount) filter (where original_rank <= 3) desc nulls last, taker)
        end as peak_rank
    from original
    group by weekend, bucket_minutes, cutoff, metric, taker
    window w as (partition by weekend, bucket_minutes, cutoff, metric)
),
residuals as (
    select weekend, bucket_minutes, cutoff, metric, bucket, original_rank,
        max(total) as total,
        sum(amount) filter (where peak_rank is null or peak_rank > 1) as peak_one,
        sum(amount) filter (where peak_rank is null or peak_rank > 5) as peak_five,
        sum(amount) filter (where weekend_rank > 1) as weekend_one,
        sum(amount) filter (where weekend_rank > 5) as weekend_five
    from original join ranked using (weekend, bucket_minutes, cutoff, metric, taker)
    group by weekend, bucket_minutes, cutoff, metric, bucket, original_rank
),
reranked as (
    select weekend, bucket_minutes, cutoff, metric, ranking_basis, omit_n, bucket,
        original_rank, coalesce(remaining, 0) as amount,
        row_number() over (
            partition by weekend, bucket_minutes, cutoff, metric, ranking_basis, omit_n
            order by coalesce(remaining, 0) desc, bucket
        ) as new_rank
    from residuals
    cross join lateral (values
        ('none', 0, total),
        ('peaks', 1, peak_one), ('peaks', 5, peak_five),
        ('weekend', 1, weekend_one), ('weekend', 5, weekend_five)
    ) omissions(ranking_basis, omit_n, remaining)
),
summary as (
    select weekend, bucket_minutes, cutoff, metric, ranking_basis, omit_n, method,
        {% for i in (1, 2, 3) %}
        max(bucket) filter (where position_in_set = {{ i }}) as bucket_{{ i }}_utc,
        max(amount) filter (where position_in_set = {{ i }}) as amount_{{ i }},
        {% endfor %}
        coalesce(sum(amount) filter (where position_in_set <= 3), 0) as peak_amount,
        sum(amount) as total_amount
    from reranked
    cross join lateral (values
        ('fixed', original_rank),
        ('reranked', case when amount > 0 then new_rank end)
    ) methods(method, position_in_set)
    where omit_n > 0 or method = 'fixed'
    group by weekend, bucket_minutes, cutoff, metric, ranking_basis, omit_n, method
)
select weekend, kind, bucket_minutes, cutoff, metric, ranking_basis, omit_n, method,
    peak_amount, total_amount, round(100 * peak_amount / nullif(total_amount, 0), 2) as peak_pct,
    bucket_1_utc, amount_1, bucket_2_utc, amount_2, bucket_3_utc, amount_3
from summary join weekends using (weekend)
order by weekend, bucket_minutes, cutoff, metric, ranking_basis, omit_n, method
