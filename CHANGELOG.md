# Changelog

## 1.3.5 — 2026-11-29

- Consolidate real-call evidence for all 60 tool names, including isolated real
  authentication and completed 3D generation/retexturing with downloaded GLBs
  inspected in Blender. Mocks are excluded from this matrix; status/list-only
  checks and earlier 1.3.4 evidence remain explicit. See the
  [real validation report](docs/validation-real-1.3.5.md).
- Package a Node preload for paid `image_to_3d` CLI calls. It prevents a second
  model submission in the process and intercepts rejected/ambiguous responses
  before the CLI's authentication retry; the global CLI bundle is not modified.
- Add `text_to_3d.generation_max_points`: when supplied, require a finite,
  nonnegative `estimated_points` within the cap and explicit `can_submit=true`
  before submitting the quoted 3D job. Invalid caps fail before the 2D phase.
  The already-generated concept remains charged if the 3D quote is rejected.
- Validate the actual installed CLI with loopback HTTP fixtures for success and
  gateway 401, alongside offline cap regressions. These tests do not prove remote
  generation or pricing. See [paid-call safeguards](docs/paid-call-safeguards-1.3.5.md).

## 1.3.4 — 2026-11-29

### Fixed

- Add explicit `image_transport="web_native"` for the website's numeric native
  image styles. Quote and submit use the same validated contract and account;
  prompts are unchanged. OAuth remains the default, with no automatic paid retry.
- Persist one-use quotes and account-bound task receipts. Existing MCP task and
  output tools can query/download these jobs without OAuth gateway history.
- Bridge native image references into OAuth 3D quotes and the text-to-3D pipeline.
  See [the native route, evidence and limits](docs/native-image-route-1.3.4.md).
- Validate all five native presets with actual installed-MCP generations, live
  queries and downloads; add 41 offline regressions (193 total tests).

## 1.3.3 — 2026-11-29

### Fixed

- Preserve all GLB/glTF skin influences by default instead of silently truncating
  them to four. Expose explicit four-influence compatibility mode with a warning.
- Preserve selected gateway correlation metadata in MCP errors for diagnosis.
  Native OAuth error 1003 remains unresolved; no generation fallback is added.
- Add real-Blender export/reimport regressions and offline diagnostic tests.
  See [evidence and limits](docs/skin-export-and-diagnostics-1.3.3.md).

## 1.3.2 — 2026-11-29

### Fixed

- Restore native OAuth style selectors by removing the blanket block and prompt
  substitution introduced in 1.3.1. Provider quote approval is preserved.
- Expose the provider-supported native style selector on `edit_image`.
- Replace workaround-policy tests with nine offline native transport regressions;
  all 134 offline tests pass. Paid retries remain disabled.
- This restores the client feature; upstream error 1003 remains unresolved.
  Document the available evidence and the exact missing provider diagnostics in
  [the investigation](docs/oauth-image-styles.md).

## 1.3.1 — 2026-11-29

The style policy below was withdrawn in 1.3.2; it did not fix native presets.

### Fixed

- Native OAuth image-style submissions are guarded before uploads following
  observed upstream error `1003`. Explicit `style_mode="prompt"` offers approximate
  styling consistently across image quote, generation, editing and text-to-3D.
  No automatic fallback or paid retry is introduced. This does not claim that
  native provider presets are repaired; see [the evidence](docs/oauth-image-styles.md).
- Added nine offline regression tests; the full offline suite now passes 134 tests.

## 1.3.0 — 2026-11-29

### Fixed
- Managed workspace paths now validate environment overrides and symbolic links
  before filesystem access. Confined mode remains path validation, not a sandbox.
- MCP contains tool-result serialization failures, rejects malformed request IDs
  and falsey invalid parameters, and safely escapes invalid Unicode on stdout.
- Blender response deadlines no longer block indefinitely on a silent pipe;
  failed startup is cleaned up, and PYTHONPATH uses the platform separator.
- OAuth invalidates an expired session for the next call without retrying the
  current paid submission.
- Text-to-3D failures preserve known task IDs and explain recovery without restart.
- Cached output registration verifies account continuity and task ownership;
  recovery validates full destination paths before reading or loading files.

- Selected GLB/glTF exports are restricted to the active scene, excluding objects
  selected in other scenes.

### Maintenance

- Added contributor guidance, security policy, current limitations, issue/PR
  templates and repository checks for version consistency and documentation links.
- CI builds the wheel and tests Linux, macOS and Windows, with current Actions
  pinned to reviewed release commits. Added dependency update configuration.
- Existing validation records remain dated evidence, not promises of exhaustive
  coverage or provider availability.

## 1.2.0 — previous public implementation

- 60 subscription and local Blender tools.
- Historical task recovery, OAuth retexturization guards and object-scope fixes
  published in `5cd89fe` and `98898cd`.
- See [operational validation](docs/validation-2026-11-29.md) and
  [expanded options](docs/validation-options-2026-11-29.md) for evidence and limits.
