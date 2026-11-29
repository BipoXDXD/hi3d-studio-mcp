# Paid-call safeguards in 1.3.5

`image_to_3d` now starts the Node CLI with a Studio-owned `--import` preload.
The installed CLI bundle stays unchanged. The preload intercepts the official
`/aigc/api/generate/model3d/submit` fetch, including a prefixed `webBase`:
it matches the decoded pathname suffix and rejects invalid or nested percent
encoding before network access. It records an attempt before sending,
refuses any second submission in that process, disables redirects, and throws
on HTTP/JSON failure before the CLI can renew authentication and replay a POST.
Polling routes remain usable. Preexisting `NODE_OPTIONS` and custom web-path
overrides are removed for this paid subprocess so they cannot bypass the guard.
A missing preload or an unsupported global launcher fails before starting the
paid command. Node must support `--import` (Node 18.19+ or a supported newer release).

This protects the reviewed CLI fetch transport, including @hi3d/hi3d-cli 2.1.2.
It does not provide cross-process idempotency: **never restart a failed paid call**.
After timeout or an ambiguous response, reconcile history and balance, then
recover the accepted task by ID. Changes to upstream submission paths or its HTTP
implementation require revalidation. Do not bypass the preload to work around errors.

For `text_to_3d`, set both caps when bounding both phases:

```json
{
  "prompt": "A simple blue toy robot",
  "confirmed": true,
  "image_transport": "web_native",
  "image_model": "GPT Image 2",
  "multi_view": false,
  "image_max_points": 10,
  "version": "v3.0",
  "model_type": "fast",
  "generation_type": "model_only",
  "pbr": false,
  "generation_max_points": 5
}
```

These numbers are example ceilings, not verified current prices. Invalid 3D
ceilings fail before generating a concept. Once a concept exists, the handler
checks the actual 3D quote's `estimated_points` and requires `can_submit=true`.
Missing, nonnumeric, negative, nonfinite or excessive costs block 3D submission.
The exact accepted quote ID is submitted once. The server remains responsible
for honoring its quote; this is not a post-charge refund mechanism.

The optional 3D cap does not impose a limit when omitted. `image_max_points`
continues to apply only to the native web 2D phase. A rejected 3D quote does not
refund or regenerate the concept. Error details retain task/quote IDs for recovery;
do not rerun the pipeline after failure.

Validation uses actual Node/fetch and, when already available, the installed CLI
against a loopback HTTP fixture. It checks one POST and no renewal on code 401,
unchanged fast/mesh/no-PBR success payload, and unchanged CLI bytes. Offline
handler tests check both image transports, quote ceilings and recovery details.
No paid service is contacted and missing optional tools are never installed.
