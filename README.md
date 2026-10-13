### Wms Custom

WMS custom app

### Project context

[Current status](docs/CURRENT_STATUS.md) is the sole live progress and blocker
record. Read it before starting an ERPNext WMS task, then check the actual Git
state, source, and test results.

The [dated README handoff archive](docs/handoffs/2026-10-13-readme-m46-archive.md)
preserves the earlier M4.6 evidence and decisions in their historical context;
it is not a fresh verification. [AGENTS.md](AGENTS.md) contains durable engineering
and context-loading rules. Do not maintain another full progress record here.

### Installation

This is a private repository at
`https://github.com/a65041230/wms_custom.git`. Use authorized Git access
and the verified `main` branch with the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/a65041230/wms_custom.git --branch main
bench --site <site-name> install-app wms_custom
```

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/wms_custom
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade

### License

mit
