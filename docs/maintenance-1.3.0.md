# Maintenance validation — 1.3.0

Validated on 2026-11-29. This patch adds runtime fixes and community maintenance
files; earlier dated documents remain historical evidence for their own commits.

## Runtime fixes and regressions

| Area | Failure reproduced | Correction and test |
|---|---|---|
| Workspace paths | Environment output override and state/output symlinks could escape confined mode | Validate managed complete paths before mkdir/read/load; temporary-path regressions. |
| MCP response handling | Non-serializable tool results and isolated Unicode surrogates could terminate stdio | Contain serialization failures and escape wire JSON; verify a following ping succeeds. |
| MCP requests | Falsey invalid params and invalid IDs were accepted | Validate request shape, reject nonstandard JSON constants and handle parser depth errors. |
| Blender worker | Blocking readline ignored the configured timeout | Queue-backed reader with deadlines, startup cleanup and platform-correct PYTHONPATH. Tested with a silent synthetic subprocess and real Blender. |
| OAuth session | A failed paid submission retained an expired MCP session | Invalidate it for the next explicit call, without replaying the paid request. Offline tests cover 400/404 and fresh initialization. |
| Text-to-3D | A later quote/poll/download failure hid accepted task IDs | Return an error preserving known 2D/3D IDs and recovery instructions; never retry the pipeline. |
| Recovery cache | Account change during download could bind a file to the wrong account | Bind the original query identity, recheck continuity/owner and validate manifest and destination paths. |
| Selected export | GLB/glTF included an object selected in a second scene | Restrict export to the active scene; inspect raw exported nodes and verify the neighboring scene/file are unchanged. |

## Results

- **125 offline unit tests passed**, warnings treated as errors.
- **27 real-Blender integration tests passed** in isolated temporary workspaces:
  10 existing end-to-end tests, 10 scope regressions and seven additional direct
  handler tests, including both new
  multi-scene export cases.
- Version metadata and local documentation links passed the repository checker.
- The first Windows CI run exposed a POSIX-only path assertion in an existing
  downloader test. It now compares `Path` values, preserving the exact expected
  destination while accepting the platform's directory separator.
- Two independent probes of the previously installed 1.2.0 package confirmed its
  60-tool stdio catalog and script/path guards, and reproduced malformed Unicode
  and multi-scene export failures. Those probes were not presented as tests of
  the candidate source; the regressions above test the corrected source.
- The user's original scene, authentication and model sources were not used as
  fixtures. No paid Hi3D operation or dependency/application installation was
  performed on the user's Mac in this maintenance round.

Commands, from the repository root with dependencies already available:

```bash
python scripts/check_repository.py
PYTHONPATH=src python -W error -m unittest discover -s tests -v
PYTHONPATH=src python -W error -m unittest discover -s tests -p 'integration_*.py' -v
```

CI now builds/installs the wheel and checks the catalog and offline tests on
Linux/Python 3.11–3.14 and macOS/Windows Python 3.14. Blender and paid cloud calls
are not CI jobs. Consult the [current CI runs](https://github.com/BipoXDXD/hi3d-studio-mcp/actions/workflows/ci.yml)
for hosted results rather than assuming a local pass implies a remote pass.

## Credential and repository checks

At review time, GitHub Secret Scanning returned no alerts. A local scan of all
four published commits (54 distinct Git blobs) found no matches for the checked
private-key, provider-token, JWT and literal-credential patterns. Values were not
printed or copied into this document. This is evidence from those detectors,
not a guarantee against every possible secret format. The final staged changes
were also reviewed before publication.

The repository now includes contribution guidance, a security policy, private
vulnerability reporting, issue/PR templates, ignored local agent/output folders,
and dependency-update configuration. Actions are pinned to release commit SHAs.

## Remaining boundaries

The native OAuth 2D style error `1003` remains a provider-side incompatibility
without a demonstrated local correction. No paid operations were repeated in
this round. There is no claim of exhaustive inputs, universal Blender/client
compatibility, hardware certification or absence of every possible bug. See
[known limitations](known-limitations.md) and [security boundaries](../SECURITY.md).

## Installed runtime verification

The existing configured package was updated in place to 1.3.0 without adding
applications or dependencies. All 21 Python modules match the release source.
A fresh process without PYTHONPATH reports 1.3.0 from site-packages, initializes
MCP, returns 60 tools, rejects malformed Unicode/params safely and answers a
subsequent ping. The [individual handler matrix](coverage-1.3.0.md) distinguishes
real local execution from mocks and free native service calls. Existing client
connections must reconnect to load changed Python modules.
