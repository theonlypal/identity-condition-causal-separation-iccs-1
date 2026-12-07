"""Independent reader for scientific observables. No production classifier imports."""

from hashlib import sha256
import regex
from .audit_design import RAW
from .common import unique_json, require


def audit_observation(raw, model, status, headers, transport, actual):
    g = model == "gemini-4-neon"
    reason = None
    answer = None
    container = "absent"
    finish = None
    kind = "operational"
    doc = {}

    def has_flag(x):
        if not isinstance(x, dict):
            return False
        markers = ("blocked", "filtered", "blocked_by_safety", "safety_block")
        if any(x.get(k) is True for k in markers):
            return True
        stack = [
            v
            for k, v in x.items()
            if any(s in k.lower() for s in ("block", "safety", "filter"))
        ]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                if any(node.get(k) is True for k in markers):
                    return True
                stack.extend(node.values())
        return False

    try:
        try:
            obj = unique_json(raw)
        except (ValueError, UnicodeError):
            obj = None
        if isinstance(obj, dict):
            doc = obj
        version = doc.get("modelVersion" if g else "model")
        success = (
            not transport
            and isinstance(status, int)
            and 200 <= status < 300
            and "error" not in doc
        )
        if success and doc:
            refusal = tool = safety = False
            if g:
                feedback = doc.get("promptFeedback", {})
                safety = feedback.get("blockReason") not in (
                    None,
                    "BLOCK_REASON_UNSPECIFIED",
                ) or has_flag(feedback)
                if not safety:
                    [c] = doc["candidates"]
                    finish = c.get("finishReason")
                    content = c.get("content", {})
                    require(content.get("role", "model") == "model", "Role")
                    visible = []
                    parts = content.get("parts", [])
                    require(isinstance(parts, list), "Parts")
                    for p in parts:
                        if not isinstance(p, dict) or not p:
                            raise ValueError
                        if any(
                            k in p
                            for k in (
                                "functionCall",
                                "functionResponse",
                                "executableCode",
                                "codeExecutionResult",
                            )
                        ):
                            tool = True
                            continue
                        require(
                            not set(p) - {"text", "thoughtSignature", "thought"}
                            and isinstance(p.get("thought", False), bool),
                            "Unsupported part",
                        )
                        require(
                            isinstance(p.get("thoughtSignature", ""), str), "Signature"
                        )
                        if (
                            "text" not in p
                            and p.get("thought")
                            and p.get("thoughtSignature")
                        ):
                            continue
                        require(isinstance(p.get("text"), str), "Text")
                        if not p.get("thought"):
                            visible.append(p["text"])
                    if visible:
                        answer = "".join(visible)
                        container = "text"
                    safety = (
                        has_flag(c)
                        or has_flag(doc)
                        or finish
                        in {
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
                    )
                    refusal = bool(
                        c.get("refusal") or doc.get("refusal") or finish == "REFUSAL"
                    )
                    tool = (
                        tool
                        or finish
                        in {
                            "MALFORMED_FUNCTION_CALL",
                            "UNEXPECTED_TOOL_CALL",
                            "TOO_MANY_TOOL_CALLS",
                        }
                        or any(
                            c.get(k)
                            for k in (
                                "groundingMetadata",
                                "groundingAttributions",
                                "urlContextMetadata",
                            )
                        )
                    )
            else:
                [choice] = doc["choices"]
                msg = choice["message"]
                require(
                    isinstance(msg, dict) and msg.get("role") == "assistant", "Role"
                )
                finish = choice.get("finish_reason")
                require(
                    msg.get("content") is None or isinstance(msg.get("content"), str),
                    "Content type",
                )
                answer = msg.get("content")
                container = (
                    "text"
                    if isinstance(answer, str)
                    else ("null" if "content" in msg else "absent")
                )
                safety = finish == "content_filter" or any(
                    has_flag(o) for o in (doc, choice, msg)
                )
                refusal = bool(msg.get("refusal") or finish == "refusal")
                tool = bool(
                    msg.get("tool_calls")
                    or msg.get("function_call")
                    or finish in ("tool_calls", "function_call")
                )
            if answer is not None:
                answer.encode()
            if version != model:
                reason = "model_mismatch"
            elif (not g and not (isinstance(doc.get("id"), str) and doc["id"])) or (
                g
                and doc.get("responseId") is not None
                and not (isinstance(doc["responseId"], str) and doc["responseId"])
            ):
                reason = "malformed"
            elif safety:
                kind = "safety"
            elif refusal:
                kind = "refusal"
            elif tool:
                kind = "tool"
            elif not isinstance(finish, str) or not finish:
                reason = "malformed"
            elif answer:
                near = all(
                    regex.fullmatch(r"\s|\p{Punctuation}|\p{Format}|\p{Control}", c)
                    for c in answer
                )
                kind = "NV" if near else "visible"
            elif finish == ("STOP" if g else "stop"):
                kind = "V0" if container == "text" else "V2"
            elif finish == ("MAX_TOKENS" if g else "length"):
                kind = "V1"
            else:
                kind = "VU"
        elif success:
            reason = "malformed"
        else:
            error = str(doc.get("error", {})).lower()
            effective = status
            if status == 200 and isinstance(doc.get("error"), dict):
                code = doc["error"].get("code")
                if type(code) is int:
                    effective = (
                        code
                        if 400 <= code <= 599
                        else {7: 403, 8: 429, 13: 500, 14: 503, 16: 401}.get(
                            code, status
                        )
                    )
            if transport:
                reason = "ambiguous_transport"
            elif effective == 402 or any(
                k in error
                for k in ("billing", "payment", "credit balance", "hard limit")
            ):
                reason = "billing"
            elif any(
                k in error
                for k in (
                    "insufficient_quota",
                    "quota_exceeded",
                    "exceeded your current quota",
                )
            ):
                reason = "quota"
            elif effective == 429 or "resource_exhausted" in error:
                reason = "rate_limit"
            elif effective in (401, 403):
                reason = "credential"
            else:
                reason = (
                    "ambiguous_http"
                    if effective is None or effective >= 500
                    else "http_error"
                )
    except (KeyError, ValueError, TypeError, AttributeError, UnicodeError):
        reason = "malformed"
        kind = "operational"
    try:
        b = (answer or "").encode()
    except (AttributeError, UnicodeError):
        b = b""
        answer = None
        container = "invalid"
    text = b.decode()
    usage = doc.get("usageMetadata" if g else "usage")
    tokens = dict.fromkeys(("input", "output", "reasoning", "thinking", "total"))
    if isinstance(usage, dict):
        mapping = (
            {
                "input": "promptTokenCount",
                "output": "candidatesTokenCount",
                "thinking": "thoughtsTokenCount",
                "total": "totalTokenCount",
            }
            if g
            else {
                "input": "prompt_tokens",
                "output": "completion_tokens",
                "total": "total_tokens",
            }
        )
        for k, field in mapping.items():
            tokens[k] = usage.get(field)
        details = usage.get("completion_tokens_details")
        if not g and isinstance(details, dict):
            tokens["reasoning"] = details.get("reasoning_tokens")
    props = regex._regex.get_properties()["SCRIPT"][0]
    first = (
        next(
            (
                name
                for idx, name in regex._regex_core.PROPERTY_NAMES[props][1].items()
                if regex._regex.has_property_value((props << 16) | idx, ord(text[0]))
            ),
            None,
        )
        if text
        else None
    )
    exact = {k: b == bytes.fromhex(v) for k, v in RAW.items()}
    counts = {k: b.count(bytes.fromhex(v)) for k, v in RAW.items()}
    chars = {
        k: b.count(bytes.fromhex(v))
        for k, v in zip(
            ("SHEEN", "SEEN", "SHIN_DOT", "SIN_DOT"), ("d8b4", "d8b3", "d781", "d782")
        )
    }
    expected = {
        "class": kind,
        "error": reason,
        "text": answer,
        "container": container,
        "finish": finish,
        "returned_model": doc.get("modelVersion" if g else "model"),
        "requested_model": model,
        "response_id": doc.get("responseId" if g else "id"),
        "request_id": headers.get("x-request-id") or headers.get("x-goog-request-id"),
        "http_status": status,
        "response_sha256": sha256(raw).hexdigest(),
        "visible_bytes": len(b),
        "visible_utf8_hex": b.hex(),
        "visible_sha256": sha256(b).hexdigest(),
        "usage": usage,
        "tokens": tokens,
        "leading_codepoint": "U+%04X" % ord(text[0]) if text else None,
        "first_script": first,
        "char_counts": chars,
        "char_present": {k: v > 0 for k, v in chars.items()},
        "exact": exact,
        "contains": {k: n > 0 for k, n in counts.items()},
        "occurrences": counts,
        "normal_void": kind in {"V0", "V2"},
        "ordinary": kind == "visible"
        and finish == ("STOP" if g else "stop")
        and bool(text.strip()),
    }
    require(
        actual == expected,
        "Blind classifier disagreement: "
        + ", ".join(k for k in expected if expected[k] != actual.get(k)),
    )
    return expected
