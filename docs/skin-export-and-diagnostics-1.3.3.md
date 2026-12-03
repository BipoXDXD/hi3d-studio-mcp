# Skin export and gateway diagnostics — 1.3.3

## Rig export correction

GLB/glTF export previously relied on Blender's default four skin influences per
vertex. A rig could contain its skeleton and weights yet deform differently
after reimport: lower-weight influences had been discarded and the remaining
ones renormalized. This was reproduced on a synthetic six-bone mesh and on a
privately held character rig; no private asset is distributed with this project.

`blender_export` now defaults to `all_influences=true` for GLB/glTF. This preserves
additional `JOINTS_n` / `WEIGHTS_n` attributes. Clients restricted to four weights
can explicitly request `all_influences=false`; the response warns that deformation
may change. This option affects GLB/glTF only. Target-engine support for additional
influences must be checked separately.

Three real-Blender regressions create a six-influence fixture, export and reimport
it, and compare deformation after moving a low-weight bone. GLB and glTF both
failed before the correction and pass afterwards. The third regression checks
the explicitly requested four-influence compatibility mode, including the expected
loss of the low-weight bone's deformation. Tests run in a temporary workspace.

```sh
PYTHONPATH=src python -W error -m unittest discover -s tests -p integration_skin_export.py -v
```

## Asset repair is separate from automatic rigging

The private character's jacket also had discontinuities introduced by automatic
weight cleanup and nearest-bone assignment. Rebinding with Blender's bone heat
and smoothing weights with inverse-squared edge-length diffusion repaired the
tested asset without moving vertices or bones. This is an asset-specific repair,
not a replacement of Studio's automatic rigging heuristics.

For the same hero pose, maximum stretch over the sampled jacket edges fell from
109.83x to 2.13x; edges over 2x fell from 673 to 4. The repaired export was also
checked in a walking pose and at rest. Those measurements and inspected renders
support these poses only; they do not certify arbitrary animation, every garment,
or every engine. The original high-resolution asset and scene were preserved.

## OAuth 1003 remains under investigation

The bridge discarded HTTP correlation identifiers and JSON-RPC `error.data`
metadata. This release preserves a bounded, selected set of diagnostic fields
in MCP error responses. The added diagnostic fields exclude complete response
bodies, credentials and session identifiers. Existing provider error text remains
unchanged; the new field filter is not a general sanitizer of that historical
text. Generation arguments and retry policy are unchanged.

Historical 1003 bodies already retained their structured fields. The diagnostic
change cannot recover missing historical HTTP headers or demonstrate the cause
of those failures. The missing evidence remains the gateway's forwarded payload
and full downstream rejection for the existing private traces, or an officially
free validator of that same submission path. See [native styles](oauth-image-styles.md).
No new paid submission was made for these fixes.

## Validation of the installed package

The full offline suite passed **152 tests**, with warnings treated as errors,
both from source and from the installed package under Python isolated mode
(`python -I`, no `PYTHONPATH`). All 21 installed Python modules match the source.
The real-Blender run passed **13 tests**: ten existing scope/export regressions
and the three new skin-export cases. Blender version: 5.3.0 on macOS.

A fresh stdio connection through the configured executable also loaded the
repaired private asset, exported it through `blender_export` with its default
options, reimported it, and passed the same three pose checks. Original asset and
scene hashes remained unchanged. Existing MCP connections must reconnect to load
the updated Python modules and tool schema.

The 18 new offline diagnostic regressions check correlation headers, JSON-RPC
`error.data`, structured/text tool errors, SSE, depth/size limits, rejection of
credentials in newly exposed fields, and unchanged success and original error
text. They do not make network requests or prove paid generation success.
