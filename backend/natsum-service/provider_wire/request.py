"""Adapt only the wire format. History, permissions and tools stay in the SDK."""
import json
import re

from codex_responses import adapt_context_outputs
from tool_wire import CHAT, MESSAGES, RESPONSES
from workspace_model import wire_body

from .catalog import arguments, invalid, wire_name


def parts(value, target):
    if isinstance(value, str):
        return value
    if not value:
        return ""
    if not isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    result = []
    for item in value:
        if isinstance(item, str):
            item = {"type": "text", "text": item}
        kind = item.get("type")
        if kind in ("text", "input_text", "output_text", "refusal"):
            result.append(item.get("text", item.get("refusal", "")))
        elif kind == "tool_reference":
            result.append(item["tool_name"])
        elif kind in ("thinking", "redacted_thinking", "reasoning"):
            continue
        elif kind in ("image", "input_image", "image_url", "document", "input_file"):
            source = item.get("source") or {}
            url = item.get("image_url") or item.get("file_data") or source.get("url")
            if isinstance(url, dict):
                url = url.get("url")
            if source.get("type") == "base64":
                url = "data:" + source["media_type"] + ";base64," + source["data"]
            match = re.fullmatch(r"data:(image/[a-zA-Z0-9.+-]+|application/pdf);base64,([a-zA-Z0-9+/=\r\n]+)", url or "")
            if not match:
                invalid("跨协议附件需要内嵌图片或 PDF")
            mime, data = match.groups()
            pdf = mime == "application/pdf"
            if target == "openai-chat-completions":
                part = ({"type": "file", "file": {"filename": "document.pdf", "file_data": url}} if pdf else
                        {"type": "image_url", "image_url": {"url": url}})
            elif target == "openai-responses":
                part = ({"type": "input_file", "filename": "document.pdf", "file_data": url} if pdf else
                        {"type": "input_image", "image_url": url})
            elif target == "anthropic-messages":
                part = {"type": "document" if pdf else "image",
                        "source": {"type": "base64", "media_type": mime, "data": data}}
            elif target == "google-generative-ai":
                part = {"inlineData": {"mimeType": mime, "data": data}}
            else:
                part = {"type": "document" if pdf else "image", "mime_type": mime, "data": data}
            result.append(part)
        else:
            invalid("所选模型协议无法传递该附件类型")
    if all(isinstance(item, str) for item in result):
        return "\n".join(result)
    text_type = "input_text" if target == "openai-responses" else "text"
    return [(dict(text=item) if target == "google-generative-ai" else dict(type=text_type, text=item))
            if isinstance(item, str) else item for item in result]


def messages(path, body, target):
    if path == RESPONSES:
        if body.get("previous_response_id") or body.get("conversation"):
            invalid("请使用完整会话记录切换供应商")
        rows = adapt_context_outputs(body)["input"]
        if isinstance(rows, str):
            rows = [{"role": "user", "content": rows}]
    else:
        rows = body["messages"]
    out, names = [], {}
    system = body.get("instructions" if path == RESPONSES else "system")
    if system:
        out.append(dict(role="system", content=parts(system, target)))

    def call(cid, name, args, namespace=None):
        alias = wire_name(name, namespace)
        names[cid] = alias
        return {"id": cid, "name": alias, "input": arguments(args)}

    def reply(cid, content, error=False):
        if not cid or cid not in names:
            invalid("工具结果缺少对应的调用")
        out.append({"role": "tool", "toolCallId": cid, "toolName": names[cid], "isError": error,
                    "content": parts(content, target)})

    for row in rows:
        kind, role = row.get("type", "message"), row.get("role")
        if kind in ("reasoning", "compaction"):
            continue
        if kind in ("function_call", "custom_tool_call"):
            args = {"input": row["input"]} if kind == "custom_tool_call" else row["arguments"]
            if not out or out[-1]["role"] != "assistant":
                out.append(dict(role="assistant", content=""))
            out[-1].setdefault("toolCalls", []).append(call(row["call_id"], row["name"], args,
                                                             row.get("namespace")))
            continue
        if kind in ("function_call_output", "custom_tool_call_output"):
            reply(row["call_id"], row["output"])
            continue
        if role == "tool":
            reply(row["tool_call_id"], row.get("content"))
            continue
        if role not in ("system", "developer", "assistant", "user"):
            invalid("供应商无法安全转换该消息")
        content = row.get("content")
        calls = []
        if path == MESSAGES and isinstance(content, list):
            keep = []
            for part in content:
                if part["type"] == "tool_use":
                    calls.append(call(part["id"], part["name"], part["input"]))
                elif part["type"] == "tool_result":
                    reply(part["tool_use_id"], part.get("content"), bool(part.get("is_error")))
                else:
                    keep.append(part)
            content = keep
        for tool in row.get("tool_calls") or ():
            fn = tool["function"]
            calls.append(call(tool["id"], fn["name"], fn["arguments"]))
        text = parts(content, target)
        if not text and not calls:
            continue
        msg = dict(role="system" if role == "developer" else role, content=text)
        if calls:
            msg["toolCalls"] = calls
        out.append(msg)
    return out


def _merge(rows, key, is_reply):
    """Group parallel tool replies in one user turn as required by these APIs."""
    result = []
    for row in rows:
        if is_reply(row) and result and is_reply(result[-1]):
            result[-1][key].extend(row[key])
        else:
            result.append(row)
    return result


def _unpack(rows):
    for row in rows:
        if isinstance(row.get("text"), list):
            yield from row["text"]
        else:
            yield row


def adapt_options(body, data, target):
    choice = body.get("tool_choice")
    if isinstance(choice, dict):
        name = (choice.get("function") or choice).get("name")
        choice = wire_name(name, choice.get("namespace")) if name else choice.get("type")
    if choice == "any":
        choice = "required"
    specific = choice and choice not in ("required", "none", "auto")
    stop = body.get("stop_sequences") or body.get("stop")
    if isinstance(stop, str):
        stop = [stop]
    generation = data
    if target == "google-generative-ai":
        generation = data["generationConfig"]
    elif target == "google-interactions":
        generation = data["generation_config"]
    for key in ("temperature", "top_p"):
        if body.get(key) is not None:
            generation["topP" if key == "top_p" and target == "google-generative-ai" else key] = body[key]
    if target.startswith("openai-"):
        if "parallel_tool_calls" in body and data.get("tools"):
            data["parallel_tool_calls"] = body["parallel_tool_calls"]
        if choice and data.get("tools"):
            if specific:
                choice = (dict(type="function", function={"name": choice}) if target == "openai-chat-completions"
                          else dict(type="function", name=choice))
            data["tool_choice"] = choice
        if target == "openai-chat-completions":
            if stop:
                data["stop"] = stop
            fmt = (body.get("text") or {}).get("format")
            if fmt and fmt.get("type") == "json_schema":
                data["response_format"] = {"type": "json_schema",
                                           "json_schema": {k: v for k, v in fmt.items() if k != "type"}}
            elif fmt and fmt.get("type") == "json_object":
                data["response_format"] = fmt
        else:
            data["store"] = False
            fmt = body.get("response_format") or {}
            if fmt.get("type") in ("json_schema", "json_object"):
                data["text"] = {"format": {"type": fmt["type"], **fmt.get("json_schema", {})}}
    elif target == "anthropic-messages":
        if stop:
            data["stop_sequences"] = stop
        if choice and data.get("tools"):
            data["tool_choice"] = (dict(type="tool", name=choice) if specific else
                                   dict(type="any" if choice == "required" else choice))
        if body.get("parallel_tool_calls") is False and data.get("tools"):
            data.setdefault("tool_choice", {"type": "auto"})["disable_parallel_tool_use"] = True
    elif target == "google-generative-ai":
        if stop:
            generation["stopSequences"] = stop
        if choice and data.get("tools"):
            mode = "ANY" if specific or choice == "required" else choice.upper()
            data["toolConfig"] = {"functionCallingConfig": {"mode": mode,
                                  **({"allowedFunctionNames": [choice]} if specific else {})}}
    elif choice and data.get("tools"):
        generation["tool_choice"] = ({"type": "allowed_tools", "mode": "any", "tools": [{"name": choice}]}
                                     if specific else "any" if choice == "required" else choice)


def translate(path, body, target, catalog, memory):
    rows = messages(path, body, target)
    maximum = (body.get("max_output_tokens") or body.get("max_completion_tokens") or
               body.get("max_tokens"))
    url, data = wire_body(target, body["model"], rows, catalog.functions, maximum)
    if url == CHAT:
        # Chat tool results accept only text. Keep all parallel results
        # consecutive, followed by one multimodal user message for their data.
        projected, media = [], []
        for row in data["messages"]:
            if row["role"] != "tool" and media:
                projected.append({"role": "user", "content": media})
                media = []
            if row["role"] == "tool" and isinstance(row["content"], list):
                extra = [p for p in row["content"] if p["type"] != "text"]
                if extra:
                    media.extend([{"type": "text", "text": "Tool output " + row["tool_call_id"]}, *extra])
                row["content"] = "\n".join(p["text"] for p in row["content"] if p["type"] == "text")
            projected.append(row)
        if media:
            projected.append({"role": "user", "content": media})
        data["messages"] = projected
        # Some providers require their own reasoning tokens on the very next
        # tool result. They never cross a provider, account or active turn.
        for row in data["messages"]:
            for fn in row.get("tool_calls", []):
                if thinking := memory.get(fn["id"], {}).get("chat"):
                    row["reasoning_content"] = thinking
    elif url == MESSAGES:
        for row in data["messages"]:
            row["content"] = list(_unpack(row["content"]))
            for part in row["content"]:
                if part["type"] == "tool_use" and (previous := memory.get(part["id"], {}).get("anth")):
                    row["content"][:0] = previous
                    break
        data["messages"] = _merge(data["messages"], "content",
                                  lambda row: row["content"][0]["type"] == "tool_result")
    elif url == RESPONSES:
        data["include"] = ["reasoning.encrypted_content"]
        output = []
        for row in data["input"]:
            if row.get("type") == "function_call":
                output.extend(memory.get(row.get("call_id"), {}).get("responses", []))
            output.append(row)
        data["input"] = output
    elif target == "google-generative-ai":
        for row in data["contents"]:
            row["parts"] = list(_unpack(row["parts"]))
            for part in row["parts"]:
                if fn := part.get("functionCall"):
                    if signature := memory.get(fn["id"], {}).get("google"):
                        part["thoughtSignature"] = signature
        data["contents"] = _merge(data["contents"], "parts",
                                  lambda row: "functionResponse" in row["parts"][0])
    else:
        steps = []
        for step in data["input"]:
            if step["type"] == "function_call":
                steps.extend(memory.get(step["id"], {}).get("steps", []))
            if "content" in step:
                step["content"] = list(_unpack(step["content"]))
            steps.append(step)
        data["input"] = steps
    adapt_options(body, data, target)
    return url, data
