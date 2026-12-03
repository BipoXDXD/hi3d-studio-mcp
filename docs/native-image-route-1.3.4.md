# Native image presets through the website subscription route

## What the controlled comparison established

Using the same account, neutral robot prompt, Nano-Banana 2 model, 1:1 ratio and
one output, the website's `image-task/img-edit` endpoint returned:

| Native request field | Result |
| --- | --- |
| `style: "stone-sculpture"` | HTTP 200, application code 1003, `style must be one of [1, 2, 3, 4, 5]`; no debit |
| `style: 1` | Accepted, completed successfully, result reports style `1`; four subscription points |

Only the style value changed between those website requests. The equivalent
OAuth request also returned 1003, but its internal forwarded body is not
available. This establishes the website's numeric contract and reproduces its
rejection; it does not claim access to, or a patch of, the provider's gateway.

## Use the corrected route in Studio

Choose `image_transport="web_native"` **before** submitting native presets.
The default remains `oauth`, preserving existing clients. Studio never catches
a paid OAuth failure and submits another task through the website.

1. Call `quote_image_generation` with `image_transport="web_native"`, the original
   prompt, model, aspect ratio and native style slug.
2. Review `estimated_points`, `parameters`, `style_native_id` and `can_submit`.
3. Call `generate_image` with the same inputs, returned `quote_id`,
   `confirmed=true`, and optionally `max_points`.
4. Use `oauth_get_task` and `get_task_outputs` with the returned **exact** task ID.
   Studio recognizes its registered native tasks and queries their website
   result endpoint directly. `allow_cached=false` still performs a live read.
   `get_task_outputs(download=true)` saves the existing images without generating
   replacements.

| Style selector | Native ID |
| --- | ---: |
| `stone-sculpture` | 1 |
| `sci-fi-armor` | 2 |
| `steampunk` | 3 |
| `filigree-ivory` | 4 |
| `urban-art` | 5 |

The live website configuration must still confirm the ID/label and model price.
No style prose is added to the prompt. This uses the official website session
and subscription balance, not the separate AK/SK API. Both OAuth and the live
website session must identify the same account.

## References, pipelines and limits

- Local reference images use the website's upload and content-audit flow; no
  extra application or dependency is installed. Existing images can be referenced
  by task ID and index. An OAuth upload token is not treated as an image URL.
- Website `EDIT` exposes edit presets separately. It does not advertise the five
  text-to-image styles. Selecting an unsupported style/operation combination
  fails explicitly before submission; Studio never silently removes the style
  or changes EDIT into TEXT_TO_IMAGE.
- Native web images are not necessarily registered in the remote OAuth history.
  Studio keeps private task receipts in its workspace. Preserve that workspace
  to retain its task routing; unknown IDs retain the existing OAuth behavior.
- `quote_generation` converts owned native image references into temporary
  OAuth uploads. The `text_to_3d` native image phase follows the same path before
  its separate OAuth 3D quote and charge. Reference order and the four-image
  limit are preserved. Temporary files are removed after upload.
- The 3D phase has a separate cost. `image_max_points` caps only the native 2D
  phase of `text_to_3d`.
- Quotes expire after 15 minutes and bind the account and input parameters.
  Price/configuration changes require a new quote. An attempted quote cannot
  be resubmitted after success, rejection, timeout or an ambiguous transport
  failure. Task IDs must be used for recovery instead of repeating generation.
- Native web mode needs an existing matching website session. It does not log
  in, switch accounts or fall back to paid API credentials.

## Validation on 2026-11-29

A fresh process of the configured, installed MCP executable reported version
1.3.4 and 60 tools. No `PYTHONPATH` override was used. Each row below represents
an actual `quote_image_generation` → `generate_image` → live `oauth_get_task`
→ `get_task_outputs(download=true)` sequence, with one output per request.
The five downloaded PNGs were opened and visually inspected. A separate free
read of each website result confirmed the corresponding stored numeric style
(1 through 5), original prompt, model and one output image.

| Native preset | ID | Generation | Live query / download | Charged points |
| --- | ---: | --- | --- | ---: |
| stone-sculpture | 1 | success | success | 4 |
| sci-fi-armor | 2 | success | success | 4 |
| steampunk | 3 | success | success | 4 |
| filigree-ivory | 4 | success | success | 4 |
| urban-art | 5 | success | success | 4 |

All five used Nano-Banana 2, ratio 1:1, and the identical, unmodified prompt:

> A small friendly blue toy robot standing upright, full body visible, plain light gray background, even studio lighting, no text.

The installed-MCP runs consumed 20 subscription points; the preceding successful
numeric control consumed four, for 24 total. Rejected slug controls produced no
debit. No extra billing or separate Open API was enabled. Visual inspection
confirms files and visibly distinct outputs, not guaranteed artistic adherence:
the urban-art result is a glossy blue toy with small lettering despite the
prompt's request for no text.

Additional real **free** checks passed: upload/audit of a local reference and
its text-to-image quote; EDIT quote using an existing native task as a source
with omitted image index (default zero) and `To Grayscale`; and an OAuth 3D
quote using the native task's downloaded-and-uploaded image. Balance remained
unchanged across these checks. No EDIT or 3D submission was sent in these checks.

The full offline suite passed **193 tests**, including **41 new tests** for
native transport/routing. It also passed against the installed package using
`python -I -W error -m unittest discover -s /path/to/checkout/tests -v` from
outside the checkout. All 22 installed Python modules matched the reviewed
source. Existing scene and character model hashes remained unchanged.

The standalone validation harness had a queue-variable shadowing error after
the first image had already succeeded and downloaded. Its variable was renamed;
the generation was not repeated. A free EDIT probe also used the invalid label
`ToGrayscale`, which was rejected before submission; the advertised
`To Grayscale` value subsequently quoted successfully. These are harness input
and bookkeeping incidents, not hidden successful test claims.

A separately authorized final four-point test also completed through installed
MCP `edit_image`: the existing urban-art task was referenced with `To Grayscale`,
then queried live and downloaded. The PNG was verified and opened. The result
is a gray robot with similar composition, but it changes decorative details
and retains a slight cool tint in lighting (maximum RGB channel difference
28/255). A strict equal-RGB check therefore failed: this is a generative edit
preset, not a deterministic grayscale filter. Transport/submission/query/download
succeeded; exact pixel or design preservation is not claimed. Total spending
including this final EDIT was 28 points, with no further paid submissions.

Coverage limits: the five real preset submissions and the EDIT exercised one
model and a narrow input set, not every combination. Native multi-view and the
full native-image-to-3D pipeline have offline coverage and/or free quotes, not
new paid end-to-end proof in this round. The remote OAuth 1003 remains a provider
issue. Already-open MCP connections can retain old modules/schema; reconnect
those clients after updating. No claim of exhaustive coverage or zero bugs is made.

## Sources

The subscription entrypoint is documented on [Hi3D MCP](https://www.hi3d.ai/mcp).
The numeric IDs, models and prices come from the website's
[public client configuration](https://www.hi3d.ai/aigc/api/image-task/client-config)
and its published frontend request shape. The object-storage signer follows
the MIT-licensed [official CLI](https://github.com/mathmagical-community/hi3d-cli);
see [third-party notices](../NOTICE.md).
