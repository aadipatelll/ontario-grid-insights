# Ontario Grid Insights

A data pipeline and dashboard for Ontario's electricity grid, built on the IESO's
[public reports](https://reports-public.ieso.ca/public/). Work in progress — full README coming soon.

## Quick start (pipeline)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

With Docker: copy `.env.example` to `.env`, then run `docker compose up`.

Data source: Independent Electricity System Operator (IESO) public reports.
