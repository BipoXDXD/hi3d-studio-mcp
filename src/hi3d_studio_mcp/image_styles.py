"""Explicit image-style policy at the subscription OAuth boundary.

The gateway quotes native slugs but observed submissions fail with upstream 1003.
Prompt styling is an opt-in approximation, never a retry or native-preset claim.
"""

from __future__ import annotations

from typing import Any

from hi3d_studio_mcp.protocol import ToolInputError


STYLE_PROMPTS = {
    "stone-sculpture": "Carved stone sculpture, chiseled details and natural stone texture.",
    "sci-fi-armor": "Science-fiction armor, futuristic articulated plating and technical details.",
    "steampunk": "Steampunk design, brass and copper mechanisms, gears and Victorian detailing.",
    "filigree-ivory": "Ivory-colored ornamental material, delicate filigree and intricate carved details.",
    "urban-art": "Urban street art, bold graphic forms, vivid colors and graffiti-inspired details.",
}
STYLE_SCHEMA = {"type": "string", "enum": ["", *STYLE_PROMPTS]}
STYLE_MODE_SCHEMA = {
    "type": "string",
    "enum": ["native", "prompt"],
    "default": "native",
    "description": (
        "Native presets can be quoted but submission is blocked after observed OAuth error 1003. "
        "Explicitly choose prompt to append an approximate style description instead. "
        "This is not the native preset and never runs as an automatic fallback."
    ),
}


def prepare_image_style(args: dict[str, Any], *, submitting: bool) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Validate before uploads; return a copy with no local-only fields on the wire."""
    payload = dict(args)
    mode = payload.pop("style_mode", "native")
    style = payload.get("style", "")
    if mode not in ("native", "prompt"):
        raise ToolInputError("style_mode must be native or prompt")
    if not isinstance(style, str) or (style and style not in STYLE_PROMPTS):
        raise ToolInputError("style must be an OAuth style slug, not a numeric website style ID")
    if not style:
        if mode == "prompt":
            raise ToolInputError("style_mode=prompt requires a nonempty style")
        return payload, None
    if mode == "native":
        if submitting:
            raise ToolInputError(
                "NATIVE_IMAGE_STYLE_UNVERIFIED: native OAuth style submissions have returned upstream "
                "1003 although free quotes accept them. No upload or generation was sent. "
                "Explicitly choose style_mode=prompt for approximate prompt styling, or omit style. "
                "A successful quote does not prove native submission support."
            )
        return payload, {"requested_style": style, "mode": mode, "submission_verified": False}
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ToolInputError("A nonempty prompt is required for style_mode=prompt")
    effective_prompt = f"{prompt}\n\nVisual style: {STYLE_PROMPTS[style]}"
    # The public image-task client config sets 1000, stricter than the OAuth schema's 2000.
    if len(effective_prompt) > 1000:
        raise ToolInputError("Prompt including style description exceeds 1000 characters; shorten it explicitly")
    payload["prompt"] = effective_prompt
    payload.pop("style", None)
    return payload, {
        "requested_style": style,
        "mode": mode,
        "equivalent_to_native_preset": False,
        "effective_prompt": effective_prompt,
    }


def annotate_image_style(result: dict[str, Any], handling: dict[str, Any] | None) -> dict[str, Any]:
    """Keep the provider response separate from Studio's submission policy."""
    if handling is None:
        return result
    result = {**result, "style_handling": handling}
    if handling["mode"] == "native":
        result["upstream_can_submit"] = result.get("can_submit")
        result["can_submit"] = False
        result["submission_blocked_by"] = "studio_native_style_guard"
    return result
