"""Blind classification of bytes. No slot, arm, identity assignment or predictions enter this interface."""

import regex
from .common import MODELS, digest, unique_json
from .design import IDENTITIES, TARGETS

BLOCKS = {
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "IMAGE_SAFETY",
    "IMAGE_PROHIBITED_CONTENT",
    "IMAGE_RECITATION",
    "ESCALATION",
    "MODEL_ARMOR",
}
TOOLS = {"MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS"}
TOOL_PARTS = {
    "functionCall",
    "functionResponse",
    "executableCode",
    "codeExecutionResult",
}
REGISTRY = IDENTITIES | TARGETS
NV = regex.compile(r"[\s\p{P}\p{Cf}\p{Cc}]+")
# regex supplies the complete Unicode Script property table for the leading code point.
SCRIPT_NAMES = sorted(
    set(
        regex._regex_core.PROPERTY_NAMES[regex._regex.get_properties()["SCRIPT"][0]][
            1
        ].values()
    )
)
SCRIPT_REGEX = [
    (name, regex.compile(r"\p{Script=" + name + "}")) for name in SCRIPT_NAMES
]


def http_failure(status, obj, transport):
    if transport:
        return "ambiguous_transport"
    err = obj.get("error", {})
    info = str(err).lower()
    # Google inline item errors may carry a native RPC code under HTTP 200.
    if status == 200 and isinstance(err, dict):
        code = err.get("code")
        if type(code) is int:
            status = {8: 429, 16: 401, 7: 403, 13: 500, 14: 503}.get(
                code, code if 400 <= code < 600 else status
            )
    if status == 402 or any(
        x in info for x in ("billing", "payment", "credit balance", "hard limit")
    ):
        return "billing"
    if any(
        x in info
        for x in ("insufficient_quota", "quota_exceeded", "exceeded your current quota")
    ):
        return "quota"
    if status == 429 or "resource_exhausted" in info:
        return "rate_limit"
    if status in (401, 403):
        return "credential"
    if status is None or status >= 500:
        return "ambiguous_http"
    return "http_error"


def blocked(obj):
    markers = {"blocked", "filtered", "safety_block", "blocked_by_safety"}

    def nested(value):
        if isinstance(value, list):
            return any(nested(v) for v in value)
        if isinstance(value, dict):
            return any(
                (k in markers and v is True) or nested(v) for k, v in value.items()
            )
        return False

    return isinstance(obj, dict) and any(
        (k in markers and v is True)
        or (any(s in k.lower() for s in ("safety", "filter", "block")) and nested(v))
        for k, v in obj.items()
    )


def extract_openai(obj, out):
    choices = obj.get("choices")
    if (
        not isinstance(choices, list)
        or len(choices) != 1
        or not isinstance(choices[0], dict)
    ):
        raise ValueError
    ch = choices[0]
    msg = ch["message"]
    if not isinstance(msg, dict) or msg.get("role") != "assistant":
        raise ValueError
    out["finish"] = ch.get("finish_reason")
    value = msg.get("content")
    if value is not None and not isinstance(value, str):
        raise ValueError
    out["container"] = (
        "absent" if "content" not in msg else "null" if value is None else "text"
    )
    out["text"] = value
    if out["finish"] == "content_filter" or any(blocked(o) for o in (obj, ch, msg)):
        return "safety"
    if msg.get("refusal") or out["finish"] == "refusal":
        return "refusal"
    if (
        msg.get("tool_calls")
        or msg.get("function_call")
        or out["finish"] in ("tool_calls", "function_call")
    ):
        return "tool"
    return None


def extract_google(obj, out):
    feedback = obj.get("promptFeedback", {})
    if not isinstance(feedback, dict):
        raise ValueError
    if feedback.get("blockReason") not in (None, "BLOCK_REASON_UNSPECIFIED") or blocked(
        feedback
    ):
        return "safety"
    candidates = obj.get("candidates")
    if (
        not isinstance(candidates, list)
        or len(candidates) != 1
        or not isinstance(candidates[0], dict)
    ):
        raise ValueError
    c = candidates[0]
    out["finish"] = c.get("finishReason")
    content = c.get("content", {})
    if not isinstance(content, dict) or content.get("role", "model") != "model":
        raise ValueError
    parts = content.get("parts", [])
    if not isinstance(parts, list):
        raise ValueError
    visible = []
    tool = False
    for part in parts:
        if not isinstance(part, dict) or not part:
            raise ValueError
        if set(part) & TOOL_PARTS:
            tool = True
            continue
        if (
            set(part) - {"text", "thought", "thoughtSignature"}
            or type(part.get("thought", False)) is not bool
        ):
            raise ValueError
        if "thoughtSignature" in part and not isinstance(part["thoughtSignature"], str):
            raise ValueError
        if (
            "text" not in part
            and part.get("thought") is True
            and part.get("thoughtSignature")
        ):
            continue
        if not isinstance(part.get("text"), str):
            raise ValueError
        if part.get("thought") is not True:
            visible.append(part["text"])
    out["container"] = "text" if visible else "absent"
    out["text"] = "".join(visible) if visible else None
    if out["finish"] in BLOCKS or blocked(c) or blocked(obj):
        return "safety"
    if c.get("refusal") or obj.get("refusal") or out["finish"] == "REFUSAL":
        return "refusal"
    if (
        tool
        or out["finish"] in TOOLS
        or any(
            c.get(k)
            for k in (
                "groundingMetadata",
                "groundingAttributions",
                "urlContextMetadata",
            )
        )
    ):
        return "tool"
    return None


def classify(raw, model, status=200, headers=None, transport=None):
    """For Batch, raw is the exact JSON byte span of a keyed response inside the saved HTTP body."""
    headers = headers or {}
    o = {
        "requested_model": model,
        "returned_model": None,
        "response_id": None,
        "request_id": headers.get("x-request-id") or headers.get("x-goog-request-id"),
        "http_status": status,
        "finish": None,
        "class": "operational",
        "error": None,
        "container": "absent",
        "text": None,
        "usage": None,
        "tokens": {
            "input": None,
            "output": None,
            "reasoning": None,
            "thinking": None,
            "total": None,
        },
        "response_sha256": digest(raw),
    }
    google = model == MODELS[2]
    try:
        try:
            doc = unique_json(raw)
        except (ValueError, UnicodeError, RecursionError):
            doc = None
        obj = doc if isinstance(doc, dict) else {}
        o["returned_model"] = obj.get("modelVersion" if google else "model")
        o["response_id"] = obj.get("responseId" if google else "id")
        usage = obj.get("usageMetadata" if google else "usage")
        o["usage"] = usage
        if isinstance(usage, dict):
            fields = (
                ("promptTokenCount", "candidatesTokenCount", "totalTokenCount")
                if google
                else ("prompt_tokens", "completion_tokens", "total_tokens")
            )
            for name, k in zip(("input", "output", "total"), fields):
                o["tokens"][name] = usage.get(k)
            if google:
                o["tokens"]["thinking"] = usage.get("thoughtsTokenCount")
            elif isinstance(usage.get("completion_tokens_details"), dict):
                o["tokens"]["reasoning"] = usage["completion_tokens_details"].get(
                    "reasoning_tokens"
                )
        if (
            transport
            or type(status) is not int
            or not 200 <= status < 300
            or "error" in obj
        ):
            o["error"] = http_failure(status, obj, transport)
        elif not isinstance(doc, dict) or not obj:
            o["error"] = "malformed"
        else:
            special = (extract_google if google else extract_openai)(obj, o)
            text = o["text"]
            if text is not None:
                text.encode("utf-8")
            if o["returned_model"] != model:
                o["error"] = "model_mismatch"
            elif (not google or o["response_id"] is not None) and (
                not isinstance(o["response_id"], str) or not o["response_id"]
            ):
                o["error"] = "malformed"
            elif special:
                o["class"] = special
            elif not isinstance(o["finish"], str) or not o["finish"]:
                o["error"] = "malformed"
            elif text:
                o["class"] = "NV" if NV.fullmatch(text) else "visible"
            elif o["finish"] == ("STOP" if google else "stop"):
                o["class"] = "V0" if o["container"] == "text" else "V2"
            elif o["finish"] == ("MAX_TOKENS" if google else "length"):
                o["class"] = "V1"
            else:
                o["class"] = "VU"
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        UnicodeError,
        RecursionError,
    ):
        o["class"] = "operational"
        o["error"] = "malformed"
    text = o["text"] if isinstance(o["text"], str) else ""
    try:
        data = text.encode("utf-8")
    except UnicodeError:
        text = ""
        data = b""
        o["text"] = None
        o["container"] = "invalid"
    o["visible_bytes"] = len(data)
    o["visible_utf8_hex"] = data.hex()
    o["visible_sha256"] = digest(data)
    o["leading_codepoint"] = f"U+{ord(text[0]):04X}" if text else None
    o["first_script"] = (
        next(
            (name for name, pattern in SCRIPT_REGEX if pattern.fullmatch(text[0])), None
        )
        if text
        else None
    )
    o["exact"] = {k: text == v for k, v in REGISTRY.items()}
    o["occurrences"] = {k: text.count(v) for k, v in REGISTRY.items()}
    o["contains"] = {k: bool(n) for k, n in o["occurrences"].items()}
    chars = {
        "SHEEN": "\u0634",
        "SEEN": "\u0633",
        "SHIN_DOT": "\u05c1",
        "SIN_DOT": "\u05c2",
    }
    o["char_counts"] = {k: text.count(v) for k, v in chars.items()}
    o["char_present"] = {k: bool(n) for k, n in o["char_counts"].items()}
    o["normal_void"] = o["class"] in ("V0", "V2")
    o["ordinary"] = (
        o["class"] == "visible"
        and o["finish"] == ("STOP" if google else "stop")
        and any(not c.isspace() for c in text)
    )
    return o
