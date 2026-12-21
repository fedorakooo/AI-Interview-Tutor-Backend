from sqlalchemy import text

# Two seconds after the first failure, then twice as long every time, up to five minutes, as in Platform Core.
NEXT_ATTEMPT_AT = text("now() + make_interval(secs => least(2 ^ least(attempts + 1, 10), 300))")
