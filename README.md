# AI usage routing

Exported from AutomationLab on 2026-08-27

[Read the matching project story](https://billgernert.com/projects/api-to-usage/).

AutomationLab routes unattended AI work through available subscription capacity. This curated repository
contains the provider-neutral admission and accounting boundary. Live usage snapshots, account data,
tokens, model names, and current fleet caps are not included. This generated repository is overwritten
by the next reviewed export.

## Admission flow

Every provider observation must be available, recent, numerically valid, below its reserved floor, and
carry a future reset time. The selected reviewer also needs fresh capacity and must be a different
provider. Missing reviewer data closes the route even when author capacity looks healthy.

`ReservationLedger` binds the task to both slots before dispatch. Its lock prevents two requests from
taking the same final slot, and the duplicate-task check prevents accounting twice. A caller releases
the reservation after the work and review finish. `route_and_dispatch` makes one provider call. A
dispatch failure releases the reservation and raises an error instead of falling through to another or
paid API route.

## Code map

- `src/ai_usage_routing/routing.py` contains policy validation, freshness and reserve checks, atomic
  reservations, selection, and metrics.
- `examples/policy.json` is a provider-neutral sample with no live capacity values.
- `tests/test_routing.py` covers absent, stale, unavailable, expired reset, reserve, duplicate,
  concurrent, dispatch-failure, and accounting paths.

## Run the tests

```text
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Limits

The private collectors translate provider usage responses into the normalized observation. The private
dispatchers invoke the selected command-line tools and record completed usage. This slice makes no
provider request and has no fallback to a paid model API.

Licensed under the Apache License, Version 2.0. See `LICENSE`.
