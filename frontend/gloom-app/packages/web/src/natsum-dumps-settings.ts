import { fileService } from "./natsum-files.js";
import type { Runtime } from "./natsum-offline.js";
import { dumpsChat } from "./natsum-dumps-chat-schema.js";
import { schemas } from "./natsum-dumps-schemas.js";

export const permissionPresets = ["read-only", "workspace-write", "danger-full-access"] as const;
export type PermissionPreset = typeof permissionPresets[number];
const validPermission = (value: unknown): value is PermissionPreset =>
  permissionPresets.some(preset => value === preset);

// Serialized from Dumps Schemastery's z.object({ defaultPreset: z.string().volatile() }).
const namespaceSchemas = {
  ...schemas,
  [dumpsChat.ns]: dumpsChat.schema,
  permission: {uid: 2, refs: {"1": {type: "string", meta: {volatile: true}},
    "2": {type: "object", meta: {default: {}}, dict: {defaultPreset: 1}}}},
} as const;
type Namespace = keyof typeof namespaceSchemas;
type Values = Record<string, unknown>;
const groups: Record<Namespace, {base: Values; fields: Record<string, string>}> = {
  [dumpsChat.ns]: {base:dumpsChat.base,fields:dumpsChat.fields},
  permission: {base: {defaultPreset: "read-only"}, fields: {defaultPreset: "defaultPermission"}},
  "agent-loop": {base: {maxParallelToolCalls:10}, fields:{maxParallelToolCalls:"maxParallelToolCalls"}},
  "bash-sandbox": {base: {timeoutMs:120000, maxOutputBytes:64000}, fields:{timeoutMs:"timeoutMs",maxOutputBytes:"maxOutputBytes"}},
  "subagent": {base:{maxDepth:1,maxActiveSubagents:8},fields:{maxDepth:"maxDepth",maxActiveSubagents:"maxActiveSubagents"}},
  "subagent-model-selection-settings": {base:{enabled:false,allowedModels:[]},
    fields:{enabled:"subagentModelSelectionEnabled",allowedModels:"subagentAllowedModels",defaultModel:"subagentDefaultModel"}},
};
const ok = (value: unknown) => ({ok:true as const, value});
const fail = (message: string) => ({ok:false as const,error:{code:"natsum/unsupported",message,details:{}}});
const record = (v: unknown): v is Values => !!v && typeof v === "object" && !Array.isArray(v);

function namespace(runtime: Runtime, ns: Namespace) {
  const {values,revision} = runtime.preferences.adapter.getSnapshot();
  const {base,fields} = groups[ns];
  const user = Object.fromEntries(Object.entries(fields)
    .filter(([,key]) => values[key] != null).map(([key,host])=>[key,values[host]]));
  return {ns,revision,user,base,value:{...base,...user},schema:namespaceSchemas[ns]};
}

async function skills(runtime: Runtime) {
  const result = new Map<string,{name:string; path:string; description:string; modelInvocable:boolean}>();
  const {mode} = runtime.getView();
  if (!["read-only","workspace-write","danger-full-access"].includes(mode.permissions?.currentValue ?? "")) return [];
  const list = (path:string) => fileService.readdir({path,includeHidden:true});
  const root = await list(runtime.info.root);
  for (const location of [".agents","skills"]) {
    const dir = root.find(e=>e.name === location && e.type === "directory");
    if (!dir) continue;
    const base = location === "skills" ? dir : (await list(dir.path)).find(e=>e.name==="skills" && e.type==="directory");
    if (!base) continue;
    for (const item of (await list(base.path)).slice(0,100)) {
      if (item.type !== "directory" || !/^[\w-]{1,64}$/.test(item.name) || result.has(item.name)) continue;
      const entry = (await list(item.path)).find(e=>e.name==="SKILL.md" && e.type==="file");
      if (!entry) continue;
      const first = await fileService.readTextFile({path:entry.path,length:4096});
      if (first.isBinary || first.totalBytes > 128*1024) continue;
      const description = /^description:\s*(.+)$/m.exec(first.content)?.[1]?.trim().slice(0,240) || item.name;
      result.set(item.name,{name:item.name,path:entry.path,description,modelInvocable:false});
    }
  }
  return [...result.values()];
}

export async function dumpsSettingsRequest(runtime: Runtime, action: string, args: unknown[]) {
  const adapter = runtime.preferences.adapter;
  if (action === "settings/describe") {
    return ok({hasDocument:false,writable:true,namespaces:(Object.keys(groups) as Namespace[]).map(ns=>namespace(runtime,ns))});
  }
  if (action === "commands/list") {
    const {values} = adapter.getSnapshot();
    return ok([{name:"plan",description:"切换计划模式，支持 on 和 off",plugin:"ui-plan"},
      {name:"permission",description:"切换本会话工作区权限",plugin:"ui-permission-presets"},
      {name:"goal",description:"设定当前会话目标",plugin:"ui-goal"}]
      .filter(command=>values["plugin."+command.plugin]!==false).map(({name,description})=>({name,description})));
  }
  // Local oMLX authentication is retained by the server. No credential references are exposed.
  if (action === "credentials/describe") return ok({});
  if (action === "skills/list") return ok({skills:await skills(runtime)});
  if (action === "commands/execute") {
    const match = typeof args[1]==="string" && /^\/([\w-]+)(?:\s+([\s\S]*))?$/.exec(args[1].trim());
    if (!match) return ok(undefined);
    const skill = (await skills(runtime)).find(candidate=>candidate.name===match[1]);
    if (!skill) return ok(undefined);
    const state = runtime.getView();
    if (state.sessionId!==args[0] || !state.ready || state.selectedFile || (Array.isArray(args[2]) && args[2].length)) {
      return fail("请在当前空闲会话中单独使用工作区技能");
    }
    runtime.attach(skill.path);
    if (runtime.getView().selectedFile!==skill.path) return fail("工作区权限已变更");
    const status = await runtime.chat.send("使用工作区技能 /"+skill.name+"，按所附文档完成以下任务。\n"+(match[2] ?? ""));
    if (status!=="sent") { runtime.attach(); return fail("技能请求未发送"); }
    return ok({commandId:crypto.randomUUID(),result:{kind:"success"}});
  }
  const [key,body,revision] = args;
  if (typeof key!=="string" || !Object.hasOwn(groups,key)) return fail("此设置由 Natsum 主窗口管理");
  const ns = key as Namespace;
  if (ns === "permission") {
    if (action !== "settings/mutate" || !Array.isArray(body) || body.length !== 1 || !record(body[0]))
      return fail("请使用会话默认权限选择器修改权限");
    const op = body[0];
    if (!Array.isArray(op.path) || op.path.length !== 1 || op.path[0] !== "defaultPreset" ||
        !(op.op === "unset" || (op.op === "set" && validPermission(op.value))))
      return fail("不支持此会话默认权限");
  }
  const fields = groups[ns].fields;
  const patch: Values = {};
  if (action === "settings/mutate" && Array.isArray(body)) {
    for (const op of body) {
      if (!record(op) || !Array.isArray(op.path) || op.path.length!==1 || typeof op.path[0]!=="string"
        || !Object.hasOwn(fields,op.path[0]) || !["set","unset"].includes(String(op.op))) return fail("设置路径无效");
      const fallback = ns === "permission" || ns === dumpsChat.ns ? groups[ns].base[op.path[0]] : null;
      patch[fields[op.path[0]]!] = op.op === "unset" ? fallback : op.value;
    }
  } else if ((action==="settings/update" || action==="settings/patch") && record(body)) {
    for (const [k,value] of Object.entries(body)) {
      if (!Object.hasOwn(fields,k)) return fail("未知配置字段");
      patch[fields[k]!] = value;
    }
  } else return fail("此操作不支持直接写入");
  if (typeof revision!=="number" || !Object.keys(patch).length || !await adapter.save(patch,revision))
    return fail("工作区设置已更新，请刷新后重试");
  return ok(namespace(runtime,ns));
}
