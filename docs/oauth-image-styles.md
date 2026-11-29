# OAuth image styles: investigation and explicit workaround

## Status

Studio 1.3.1 now prevents native-style submissions that could encounter the
observed OAuth error `1003`. It offers an **explicit prompt-style alternative**.
This is a client safeguard and workaround, **not a demonstrated repair of the
provider's native presets**. No paid submission was made during this investigation.

## Evidence collected on 2026-11-29

| Check | Observed result | What it establishes |
| --- | --- | --- |
| Earlier real submissions | `stone-sculpture` with GPT Image 2 and `urban-art` with Nano-Banana 2 returned gateway rejection, upstream code `1003` | Two historical failures, not exhaustive failure of all combinations |
| Current OAuth `tools/list` | Quote and creation schemas both require the same five string slugs | Studio's existing slug serialization matches the advertised OAuth contract |
| Current free quotes | All five slugs accepted and preserved; Nano-Banana 2 quoted 4 points | Quote acceptance only; no generation validation |
| Numeric alternatives | Both `1` and `"1"` rejected by the OAuth schema | Sending website IDs directly through OAuth is not a valid fix |
| Additional free quotes | GPT Image 2 plus stone style accepted at 10 points; Nano-Banana 2 plus urban style and multiview accepted at 8 | Those quote combinations work; submission remains untested |
| Public website config and JavaScript | Website styles use numeric keys 1–5; the image form forwards its selected key to its image-task endpoint | Website and OAuth expose different style representations |

Sources: [official image configuration](https://www.hi3d.ai/aigc/api/image-task/client-config),
[official website application](https://www.hi3d.ai/workspace), and authenticated
read-only OAuth discovery/quotes. Public JavaScript was inspected; the website's
generation endpoint was **not called**. Account data and raw request identifiers
are intentionally excluded from this public record.

The evidence localizes the mismatch to the boundary between the advertised
OAuth contract and downstream generation, rather than showing that Studio uses
an invalid slug. A missing or incorrect gateway conversion is a plausible
explanation, **not a proven root cause**: the gateway implementation is unavailable,
and a quote does not exercise its generation path. Changing slugs to numeric IDs
would contradict the current OAuth schema.

## Studio behavior

The policy is shared by `quote_image_generation`, `generate_image`, `edit_image`
and `text_to_3d`:

- With no style, existing behavior remains unchanged.
- `style_mode="native"` is the default. A nonempty native style can still be
  quoted for diagnosis, but Studio returns `can_submit=false`, preserves the
  provider's value in `upstream_can_submit`, and identifies
  `submission_blocked_by="studio_native_style_guard"`.
- A native-style submission raises `NATIVE_IMAGE_STYLE_UNVERIFIED` locally before
  upload or any generation call. All five native selectors are guarded
  conservatively; only two have historical failed-submission evidence.
- `style_mode="prompt"` must be selected explicitly with a style. Studio appends
  its own short visual description to the original prompt, omits the native
  selector from the provider request, and exposes the effective prompt under
  `style_handling`. This is an approximation, not the provider's native preset.
- Quote and creation use the same style transformation. The augmented prompt
  must fit the website's 1000-character limit; Studio rejects overflow instead
  of silently truncating. The provider's OAuth schema advertises a looser limit.
- References, model, aspect ratio and multiview choices are preserved. Image-edit
  `presets` are a separate provider feature, not aliases for these style slugs.
- No failed submission triggers an automatic switch, second submission or retry.
  Existing task recovery and no-paid-retry protections remain in effect.

Example **free quote**, which does not generate an image:

```json
{
  "prompt": "A small mechanical owl on a plain background.",
  "model_name": "Nano-Banana 2",
  "style": "steampunk",
  "style_mode": "prompt"
}
```

Use the same style choices for a separately authorized generation. The mode
does not make generation free or establish a quality guarantee. Do not select
prompt mode automatically after a native submission has already failed.

## Validation and limits

The new nine-test regression suite failed on the previous implementation and
passes with the policy. The full suite passes **134 tests**, with warnings treated as
errors:

```sh
PYTHONPATH=src python -W error -m unittest discover -s tests -v
```

Coverage includes all five selectors across three submitting handlers, guarding
before uploads, guarded quote results, identical style transformation for quote
and submission, preserved edit references, the text-to-3D sequence, invalid
inputs, length overflow, unchanged no-style behavior, all four schemas, and no
retry after a simulated provider rejection. Remote submissions in these tests
are **mocks**, not paid end-to-end validation.

Real MCP stdio checks used the executable configured in the client, with no
`PYTHONPATH` override. All five prompt-style quotes were accepted at 4 points
each, with the effective prompt preserved and no native selector sent. A native
quote retained the provider's approval but exposed Studio's local block. Balance
was unchanged; no generation was submitted.

The final installed 1.3.1 package reports 60 tools and the four updated schemas;
all 22 installed Python modules match the source. All 134 offline tests pass
against the installed package under Python isolated mode. An independent check
also reran the nine new regressions from the installed package successfully.
The original project scene's SHA-256 remains unchanged. Reconnect existing MCP
sessions to load the updated modules and tool schemas.

The earlier [27 real-Blender tests](maintenance-1.3.0.md) remain dated evidence;
this change does not modify Blender code and does not claim a new Blender run.
Native preset generation, exact artistic equivalence and future provider
availability remain unproven. The guard should only be relaxed with an updated
supported contract and separately authorized successful submission evidence.
