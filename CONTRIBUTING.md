# Contributing

Thanks for taking a look. The quickest way to get a working setup is `docker compose up --build` plus `cd web && npm ci && npm run dev`; see the [README](README.md#run-it-locally).

Before opening a pull request:

```bash
cd backend && ruff check src tests && ruff format --check src tests && mypy src && pytest
cd gateway && go vet ./... && go test -race ./...
cd web && npm run build
```

Changes to seat allocation, booking or payments need a test that fails without the change. The concurrency tests in `backend/tests/test_concurrency.py` show the pattern: start many tasks behind one `asyncio.Event`, release them together, then audit the database.
