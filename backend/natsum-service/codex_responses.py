"""Translate Codex's Responses MCP namespaces to the local model's ordinary function vocabulary."""
import json
from omlx import ModelError


def flatten(body, original):
    tools, offered = [], {}
    for group in body.get("tools", []):
        namespace = group.get("name") if group.get("type") == "namespace" else None
        if namespace is not None and namespace not in ("mcp__natsum", "mcp__natsum__", "natsum"):
            continue
        for item in group.get("tools", []) if namespace else [group]:
            name = item.get("name")
            if item.get("type") != "function" or not original(name):
                continue
            if not namespace and not name.startswith("mcp__natsum__"):
                continue
            # The same visible name must always identify exactly one native MCP tool.
            if name in offered:
                raise ModelError(502, "ambiguous_tool", "Codex MCP 目录出现重复工具名")
            offered[name] = namespace
            tools.append(item)
    if tools:
        body["tools"] = tools
    else:
        for key in ("tools", "tool_choice", "parallel_tool_calls"):
            body.pop(key, None)
    body["input"] = [
        {key:value for key,value in row.items() if key != "namespace"}
        if isinstance(row,dict) and row.get("type") == "function_call"
        and row.get("namespace") and offered.get(row.get("name")) == row["namespace"] else row
        for row in body.get("input", [])
    ]
    return offered


def restore(raw, offered):
    """Restore the actual tool's advertised namespace on each real Responses item before Codex sees it."""
    translated = bytearray()
    for line in raw.splitlines(keepends=True):
        if line.startswith(b"data:") and line[5:].strip() not in (b"", b"[DONE]"):
            event = json.loads(line[5:])
            items = [event.get("item"), *((event.get("response") or {}).get("output") or [])]
            changed = False
            for item in items:
                if not isinstance(item,dict) or item.get("type") != "function_call":
                    continue
                name = item.get("name")
                if name not in offered or item.get("namespace") not in (None, offered[name]):
                    raise ModelError(403, "unknown_tool", "模型未使用本轮 Codex MCP 工具目录")
                if offered[name]:
                    item["namespace"] = offered[name]
                    changed = True
            if changed:
                line = b"data: " + json.dumps(event,ensure_ascii=False,separators=(",",":")).encode() + b"\n"
        translated.extend(line)
    return translated

def adapt_context_outputs(body):
    """Keep Codex's unsolicited context (such as an active goal) out of tool replies.

    App-server may attach a namespaced output with no preceding function call.
    The local chat template requires a real matching call id for every tool
    result. Carry such context as data on the original input, never invent calls,
    grant it system authority, or disturb paired calls and their ids.
    """
    items=body.get('input')
    if not isinstance(items,list):return body
    converted=[]
    for row in items:
        if (not isinstance(row,dict) or row.get('type')!='function_call_output'
                or row.get('call_id') or not isinstance(row.get('name'),str)):
            converted.append(row)
            continue
        label='.'.join(v for v in (row.get('namespace'),row['name']) if isinstance(v,str) and v)
        content=[{'type':'input_text','text':'[Codex context: '+label+']\n'}]
        output=row.get('output','')
        for value in output if isinstance(output,list) else [output]:
            if isinstance(value,dict) and value.get('type') in ('input_image','input_file','input_text'):
                content.append(value)
            else:
                content.append({'type':'input_text','text':value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)})
        converted.append({'type':'message','role':'user','content':content})
    return {**body,'input':converted}
