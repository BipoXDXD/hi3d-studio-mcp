# Native OAuth image styles: unresolved upstream error 1003

## Working route provided by Studio 1.3.4

The website rejects style slugs with the explicit error `style must be one of
[1, 2, 3, 4, 5]`. A controlled request changing only the value to numeric `1`
completed successfully. Studio integrates this native contract through explicit
`image_transport="web_native"`, one-use quotes and existing task/output tools.
See [usage and validation](native-image-route-1.3.4.md). This does not claim that
the provider's OAuth gateway implementation has changed.

## Follow-up in 1.3.3

Four additional free quote probes distinguish visual styles from edit presets.
Edit without a reference and a text-to-image request using an edit preset were
rejected. With an existing reference, both `style="stone-sculpture"` and the
separate `presets=["To Grayscale"]` were preserved and quoted successfully.
No submission followed; the balance was unchanged. This verifies the quote
contract, not the native generator's execution.

The bridge also discarded correlation headers and JSON-RPC `error.data`.
Selected metadata now reaches the MCP error response; the original error text
is retained. Existing historical 1003 structured bodies already survived the
bridge, so this is a diagnostic improvement rather than a demonstrated upstream
fix. The [1.3.3 evidence](skin-export-and-diagnostics-1.3.3.md) separates these results.

## Current behavior in 1.3.2

Native style selectors are restored. Studio forwards the selected slug and the
original prompt through OAuth without replacing the style with prose, blocking
all native presets, or overriding the provider's quote approval. `edit_image`
also exposes the native style selector advertised by the provider's edit schema.

The blocking policy and `style_mode="prompt"` introduced in 1.3.1 were not a fix
for the requested native feature and have been removed. This release corrects
that local regression. **It does not claim to fix upstream error 1003.**
Existing no-paid-retry, account isolation and billing protections remain intact.

## Evidence and what it means

| Check on 2026-11-29 | Result | Limit |
| --- | --- | --- |
| Original error records | Two native-style calls returned `GATEWAY_REJECTED`, upstream HTTP 200/code 1003, `retryable=false`, schema version 2 | Records contain gateway errors and trace references, not the full downstream request/response |
| Historical successful calls without a selector | Same GPT Image 2/aspect ratio and Nano-Banana 2/aspect ratio combinations also succeeded | The prompts differ; these are not controlled comparisons that isolate style as the cause |
| OAuth initialization | `hi3d-mcp` 0.2.0, protocol 2025-03-26; tools capability only | No additional resource/prompt documentation advertised |
| Resource, resource-template and prompt listing | Each returns JSON-RPC -32601, method not found | No diagnostic contract available through those mechanisms |
| Current OAuth quote and creation schemas | Both accept the same five string slugs | The Studio's slug representation matches the advertised contract |
| Free native quotes | All five slugs accepted and preserved; integer `1` and string `"1"` rejected | Quotes calculate price; they do not exercise downstream generation |
| Public website code | Numeric style keys 1–5 are forwarded to its image-task endpoint | A different representation does not prove a faulty gateway conversion |
| Studio transport inspection and offline capture | Original prompt and slug survive JSON serialization; request is JSON-RPC `tools/call` with JSON content type and negotiated protocol headers | No downstream generator implementation is visible |
| Official public documentation/source search | Documented subscription endpoint is `https://agent.hi3d.ai/mcp`; no public implementation of this gateway was located | The separately billed API is not an authorized substitute |

The known slugs are `stone-sculpture`, `sci-fi-armor`, `steampunk`,
`filigree-ivory` and `urban-art`. The original failures involved the first and
last, respectively with GPT Image 2 and Nano-Banana 2. The original prompts were
short ASCII text, so there is no evidence that Unicode or prompt length caused
those failures.

Sources: [official subscription MCP documentation](https://www.hi3d.ai/mcp),
[official image configuration](https://www.hi3d.ai/aigc/api/image-task/client-config),
[official website application](https://www.hi3d.ai/workspace), plus authenticated
read-only OAuth discovery and quotes. The website request wrapper uses JSON,
web-session credentials and client metadata; Studio uses the documented OAuth
MCP transport. Browser credentials or headers are not copied into OAuth calls.
No generation endpoint was called during this investigation.

## What is still missing for a native fix

No local serialization defect explaining 1003 has been demonstrated. A gateway
conversion problem remains a hypothesis, not an established cause. To determine
and repair it without spending credits, the provider needs to expose or inspect:

1. The full downstream request and response for the existing failed trace IDs,
   including the underlying error message that the gateway reduced to 1003.
2. The gateway's native-style conversion and default handling: operation,
   style value/type, image count, multiview, aspect ratio, reference inputs and
   model mapping. These must be checked against the generator's actual contract.
3. A documented validation-only route or no-charge fixture exercising that
   conversion, or source access sufficient to reproduce the fault offline.

The current advertised tool catalog has no documented validation-only generation
operation. Neither `confirmed=false` nor an intentionally invalid generation
request is a safe substitute. No such submission was attempted. No website
account, paid Open API fallback or authentication change was used. Diagnostic
trace IDs and raw records are retained privately; nothing was sent to support.

## Reproducible local tests

```sh
PYTHONPATH=src python -W error -m unittest discover -s tests -v
```

The offline suite passes **134 tests**, including nine native-selector tests.
The new suite first failed against 1.3.1, demonstrating the local regression.
It now checks all five selectors, provider quote approval, image references,
text-to-3D's first request, actual JSON byte serialization into a mocked HTTP
opener (including Unicode), unchanged no-style behavior, separate edit presets,
and propagation of provider rejection without retry or prompt fallback.
Sockets are blocked in these tests. Creation responses are mocks, not proof of
successful native generation. The previous [Blender results](maintenance-1.3.0.md)
remain historical; no Blender code was changed in this investigation.

The installed 1.3.2 package also passed the 134-test suite under Python isolated
mode. Fresh stdio through the configured executable exposed 60 tools, native
selectors on the four image entrypoints, and no `style_mode`. A real free quote
preserved the native selector, original prompt and provider approval. Balance
and the original scene hash were unchanged. No generation was submitted. Existing
MCP connections need reconnecting to load the updated package and catalog.
