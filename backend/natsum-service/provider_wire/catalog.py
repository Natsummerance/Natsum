"""Reversible tool-name mapping across native SDKs and user-selected APIs."""
import hashlib
import json
import re

from omlx import ModelError
from tool_wire import CHAT, MESSAGES, RESPONSES


def invalid(detail):
    raise ModelError(400, "provider_protocol", detail)


def arguments(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            invalid("供应商返回了不完整的工具参数")
    if not isinstance(raw, dict):
        invalid("工具参数应为对象")
    return raw


def wire_name(name, namespace=None):
    if not isinstance(name, str) or not name:
        invalid("工具缺少名称")
    full = namespace + "__" + name if namespace else name
    if re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", full):
        return full
    return re.sub(r"[^a-zA-Z0-9_-]", "_", full)[:49] + "_" + hashlib.sha256(full.encode()).hexdigest()[:14]


class Catalog:
    def __init__(self, path, body):
        self.original = {}
        self.functions = []
        for tool in body.get("tools") or []:
            if path == RESPONSES and tool.get("type") == "namespace":
                for nested in tool.get("tools", []):
                    self.add(path, nested, tool["name"])
            else:
                self.add(path, tool)

    def add(self, path, item, namespace=None):
        kind = item.get("type", "function")
        if kind not in ("function", "custom"):
            # Server tools are tied to the upstream API. Only client tools have a
            # corresponding local implementation. Never invent a server tool.
            return
        fn = item["function"] if path == CHAT else item
        custom = path == RESPONSES and kind == "custom"
        name = fn["name"]
        alias = wire_name(name, namespace)
        if alias in self.original:
            invalid("转换后的工具名冲突")
        self.original[alias] = (name, namespace, custom)
        desc = fn.get("description", "")
        schema = fn.get("input_schema" if path == MESSAGES else "parameters")
        if custom:
            syntax = fn.get("format") or {}
            schema = {"type": "object", "properties": {"input": {"type": "string",
                       "description": "Raw tool input. " + syntax.get("definition", "")}},
                      "required": ["input"], "additionalProperties": False}
        if schema is None:
            schema = {"type": "object", "properties": {}}
        self.functions.append({"name": alias, "description": desc, "inputSchema": schema})

    def restore(self, calls):
        result = []
        for call in calls:
            key = call["name"]
            if key not in self.original:
                invalid("供应商返回了本轮未提供的工具")
            name, namespace, custom = self.original[key]
            args = arguments(call["arguments"])
            if custom and (set(args) != {"input"} or not isinstance(args["input"], str)):
                invalid("自定义工具的原始参数无效")
            result.append({"id": call["id"], "name": name, "namespace": namespace,
                           "custom": custom, "args": args})
        return result
