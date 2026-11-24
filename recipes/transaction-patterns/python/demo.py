"""Run the two-doctor race in each setup and print who got leave. Uses DATABASE_URL."""
from scenarios import SETUPS, apply_schema, connect, two_doctors

with connect() as conn:
    apply_schema(conn)
for setup in SETUPS:
    r = two_doctors(setup)
    abe, betty = r["abe"], r["betty"]
    print(f"{setup:26} Abe {abe[0]:8} Betty {betty[0]:8} (attempts {betty[1]})  on call: {r['on_call']}")
