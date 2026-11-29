# Security policy

## Reporting

Report vulnerabilities through
[GitHub private vulnerability reporting](https://github.com/BipoXDXD/hi3d-studio-mcp/security/advisories/new).
Include the affected version, minimal reproduction and impact. Never post tokens,
cookies, signed asset URLs or personal models in public issues. If a credential
was exposed, revoke it with its provider; removing a file from the current branch
does not remove it from Git history.

Fixes are maintained on `main`; older snapshots are not separately maintained.
A clean scan is not proof that no vulnerability exists.

## Trust boundaries

- This is a local stdio server running with the user's OS permissions, not a
  remotely authenticated multi-user service. Only connect trusted clients.
- `blender_run_script` executes Python. Use `--no-scripts` when it is not needed.
- `--confine-workspace` validates managed paths, including environment-derived
  output directories and symbolic links. It is not an OS/process sandbox and
  cannot isolate arbitrary Python, add-ons or every referenced asset file.
  Use OS-level isolation for untrusted inputs.
- Quote and approve subscription costs before spending. Possession of credentials
  does not authorize a paid operation.
- OAuth cached recovery is explicitly marked. The separate CLI completed-record
  reader requires matching OAuth/web identities.
- HTTPS validation rejects private addresses and unsafe redirects. It is not a
  substitute for network isolation against hostile DNS or network infrastructure.

## Repository hygiene

Runtime state, environment files, agent configuration and generated outputs are
ignored. Tests use synthetic credentials. GitHub Secret Scanning and push
protection are enabled for this public repository; their coverage is not exhaustive.
Review every staged diff before publishing and keep raw private logs out of Git.
