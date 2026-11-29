{#- One filter of a named input of question.yaml, as a SQL list: ('a', 'b'). bj answer passes the filters in
    var('inputs'), by input name and key, so a question's subject is written once, in question.yaml. A compile
    without it, as CI runs, still compiles, and the SQL fails when run, so no answer comes from a list that
    matches nothing. When bj answer passed filters but not this one, the message names the ones it has, so a
    misspelled input or key shows next to the right name. -#}
{%- macro input_values(input, key) -%}
{%- set inputs = var('inputs', {}) -%}
{%- set values = inputs.get(input, {}).get(key) -%}
{%- if values -%}
({%- for value in values -%}'{{ value | replace("'", "''") }}'{{ ', ' if not loop.last }}{%- endfor -%})
{%- elif input in inputs -%}
('{{ ("input " ~ input ~ " in question.yaml has no values for " ~ key ~ "; its filter keys: " ~ (inputs[input] | join(", "))) | replace("'", "''") }}'::bigint)
{%- elif inputs -%}
('{{ ("question.yaml has no input " ~ input ~ " with a filter; inputs with one: " ~ (inputs | join(", "))) | replace("'", "''") }}'::bigint)
{%- else -%}
('no values for {{ input }}.{{ key }}: run bj answer'::bigint)
{%- endif -%}
{%- endmacro %}
