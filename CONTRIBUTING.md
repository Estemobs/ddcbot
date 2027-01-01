# Contributing

Thank you for wanting to contribute to DDCBot!

## Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dashboard.txt
python main.py
```

## Checks before a PR

```bash
flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics
python -m compileall -q .
pytest -q
```

## Architecture

- The cogs live in `cogs/`, the SQLite database and its migrations in `data/`, `main.py` stays at the root.
- See `docs/architecture.md` for the details of the architecture (cogs, SQLite persistence, admin gate, diagnostics).

## Pull requests

1. Describe the problem that is solved.
2. Run the checks above.
3. Try the bot in a Discord test server.
4. Mention the related issue in the description.

## License

This project is under the GNU General Public License v3.0 (GPL-3.0). Every contribution is accepted under this license; any modified or redistributed version must stay under GPL-3.0 with the source code.
