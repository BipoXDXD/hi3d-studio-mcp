# Contributing

Hi3D Studio is a community-maintained, unofficial MCP server. Prefer small changes
with a reproducible bug and a focused regression test. Read the
[known limitations](docs/known-limitations.md) before opening an issue.

## Repository layout

- `src/hi3d_studio_mcp/`: MCP protocol, cloud bridges and local Blender tools.
- `tests/test_*.py`: offline tests with synthetic data and mocked cloud services.
- `tests/integration_*.py`: real-Blender tests with temporary workspaces.
- `docs/`: operational evidence, revalidation and current support boundaries.
- `scripts/`: repository checks and implementation notes.

## Development and checks

Use Python 3.11+. If you choose to install development dependencies, create a
virtual environment and install the checkout with `python -m pip install -e .`.
Agents must obtain permission before installing applications, dependencies or
models on a user's computer. Never install a slicer merely to satisfy a test.

With dependencies already available, run from the repository root:

```bash
python scripts/check_repository.py
PYTHONPATH=src python -W error -m unittest discover -s tests -v
PYTHONPATH=src python -m hi3d_studio_mcp --list-tools
```

The `PYTHONPATH=src` examples use a POSIX shell; omit the prefix on PowerShell
when using an editable installation. Optional integration tests require Blender
already installed:

```bash
PYTHONPATH=src python -m unittest discover -s tests -p 'integration_*.py' -v
```

Use temporary workspaces and synthetic scenes. Never test against a user's live
scene or private models. Do not add automatic installation or paid calls to tests.

## Change requirements

- Preserve subscription-only billing and account identity guards.
- Never automatically retry a paid submission after an ambiguous error.
- Bind task recovery to account and task; mark cached results explicitly.
- Preserve neighboring objects and existing files during local operations.
- Add regression tests for behavior changes. Do not invent tests for docs-only work.
- Update relevant documentation and the changelog; distinguish offline, local
  Blender, live free queries and paid end-to-end evidence.
- Keep stdout limited to MCP NDJSON responses.
- Do not commit credentials, signed URLs, personal paths, private models or raw
  account responses. Use minimal synthetic reproductions.

Bug reports should include versions, tool name, sanitized arguments, expected
behavior and actual error. Do not regenerate a paid model to report a query failure.
Use [SECURITY.md](SECURITY.md) for vulnerabilities or credential exposure.

CI builds a wheel and checks offline tests and the catalog on Linux, macOS and
Windows. It does not certify every Blender release, client UI, cloud parameter
combination or physical printing workflow.
