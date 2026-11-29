# Known limitations

Dated evidence is in [operational validation](validation-2026-11-29.md),
[expanded options](validation-options-2026-11-29.md) and
[independent revalidation](revalidation-2026-11-29.md).

## Hi3D cloud

- Studio 1.3.4 provides an explicit [website-native image route](native-image-route-1.3.4.md)
  for numeric style presets: use `image_transport="web_native"` on both quote and
  generation. This uses the same subscription account and requires its existing
  web session. It is not a change to the provider's remote OAuth gateway.
- Native 2D style presets via OAuth returned error `1003` in two historical
  submissions. Native selectors are forwarded unchanged again in 1.3.2; the
  blanket block and prompt substitute from 1.3.1 have been removed. The upstream
  error remains unresolved. See the [evidence and missing diagnostics](oauth-image-styles.md).
- The OAuth gateway may reject historical task reads. Cached recovery needs valid
  account history and, for files, a registered GLB. `allow_cached=false` requires
  a live response.
- CLI recovery is a separate live read of completed records. It requires matching
  OAuth/web accounts and a verifiable task/GLB; it cannot replace unfinished-task
  polling.
- Legacy `image_to_3d`, `query_task` and task-based `download_asset` require OAuth
  identity verification in addition to CLI web login. The guard is intentional.
- Paid errors can be ambiguous. Do not automatically retry or restart a text-to-3D
  pipeline after a later failure. Inspect known task IDs and recover outputs first.
- Hi3D controls prices, queues, available models, asset links and topology counts.
  Historical tests do not guarantee future availability or exact polygon counts.

## Local tools and coverage

- Full Blender integration has been exercised on macOS with Blender 5.3.0; the
  broader advertised Blender range is not exhaustively verified.
- CI checks unit tests, wheel installation and the catalog across OSes. It does
  not run paid generations or certify printing/embroidery hardware.
- Rigging and retopology success do not guarantee artistic quality, exact counts,
  printability of every input or fit of physical connectors.
- Automatic rig weights can deform loose garments poorly and need asset-specific
  repair. GLB/glTF now preserves all influences by default; consumers limited to
  four influences need explicit compatibility export and visual inspection.
  See [the rig/export regressions](skin-export-and-diagnostics-1.3.3.md).
- Slicer handoff requires an installed application. It does not install one or
  validate G-code. Optional neural/rendering dependencies need installation approval.
- Path confinement is not a sandbox; see [Security](../SECURITY.md).
- The 60-tool matrix covers real operations, not every input, format, client,
  combination of parameters or clean installation.
