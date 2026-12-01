"""Shared, fixed weekday arithmetic; contains no database access."""

WORKDAYS_BETWEEN_TEMPLATE = (
    "((({hi} - {lo}) / 7 * 5"
    " + (({hi} - {lo}) % 7"
    "    - (GREATEST(0, LEAST(({wa} - 1) + (({hi} - {lo}) % 7), 7) - GREATEST({wa} - 1, 5))"
    "       + GREATEST(0, LEAST(({wa} - 1) + (({hi} - {lo}) % 7), 14) - GREATEST(({wa} - 1) + 7, 12)))))"
    " * SIGN({b}::date - {a}::date))"
)
