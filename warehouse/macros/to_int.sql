{% macro to_int(expr) -%}
    case when ({{ expr }}) ~ '^[+-]?[0-9]+$' then ({{ expr }})::int end
{%- endmacro %}
