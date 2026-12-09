// Headless Codex only. A fresh CODEX_HOME never reads the user's Codex profile.
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { once } from "node:events";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { kernelUrl } from "../natsum-mcp/kernel-url.mjs";
const path = fileURLToPath(new URL(`./node_modules/@openai/codex-${process.platform}-${process.arch}/vendor/${process.platform === "darwin" ? "aarch64-apple-darwin" : "x86_64-unknown-linux-musl"}/bin/codex`, import.meta.url));
const emit = value => process.stdout.write(JSON.stringify(value) + "\n");
const { NATSUM_OPENAI_BASE_URL: base, NATSUM_OPENAI_API_KEY: key } = process.env;
const lines = createInterface({input: process.stdin});
let codexHome;
try {
  const { value: raw } = await lines[Symbol.asyncIterator]().next();
  const input = JSON.parse(raw);
  if (!/^http:\/\/127\.0\.0\.1:\d+\/v1$/.test(base) || !key) throw new Error("relay");
  const mcp = kernelUrl()?.href;
  codexHome = await mkdtemp(join(tmpdir(), "natsum-codex-"));
  if (mcp) {
    // The capability stays out of argv. This fresh CODEX_HOME contains only this turn's server.
    const config = ["[mcp_servers.natsum]", "url = " + JSON.stringify(mcp), "required = true",
      "startup_readiness = \"connection\"", "startup_timeout_sec = 12", "tool_timeout_sec = 600",
      "default_tools_approval_mode = \"approve\""].join("\n");
    await writeFile(join(codexHome,"config.toml"), config + "\n", {mode:0o600, flag:"wx"});
  }
  const args = ["exec", "--json", "--ephemeral", ...(mcp ? [] : ["--ignore-user-config"]), "--ignore-rules", "--skip-git-repo-check",
    "--sandbox", "read-only", "--model", input.model];
  const settings = {
    model_provider: "natsum",
    "model_providers.natsum.name": "Natsum",
    "model_providers.natsum.base_url": base,
    "model_providers.natsum.env_key": "NATSUM_OPENAI_API_KEY",
    "model_providers.natsum.wire_api": "responses",
    "model_providers.natsum.request_max_retries": 0,
    "model_providers.natsum.stream_max_retries": 0,
    "model_providers.natsum.supports_websockets": false,
    approval_policy: "never", model_reasoning_effort: input.reasoning_effort,
    "features.shell_tool": false, "features.multi_agent": false, "features.apps": false,
    "features.unified_exec": false, "features.shell_snapshot": false,
    "features.tool_search": false, "features.tool_search_always_defer_mcp_tools": false,
    "features.code_mode": false, "features.code_mode_only": false, "features.js_repl": false,
    "features.apply_patch_freeform": false, "features.computer_use": false, "features.browser_use": false,
    "features.plugins": false, "tools.update_plan.enabled": false,
    "analytics.enabled": false, "feedback.enabled": false, web_search: "disabled",
    check_for_update_on_startup: false, project_doc_max_bytes: 0,
  };
  for (const [k, v] of Object.entries(settings)) if (v !== undefined) args.push("-c", k + "=" + JSON.stringify(v));
  const proc = spawn(path, [...args, "-"], {env: {...process.env, CODEX_HOME: codexHome}, stdio:["pipe","pipe","ignore"]});
  const end = once(proc, "exit");
  proc.stdin.on("error", () => {});
  proc.stdin.end(input.messages.at(-1).content);
  let complete = false, answered = false;
  for await (const line of createInterface({input: proc.stdout})) {
    let event;
    try { event = JSON.parse(line); } catch { continue; }
    if (event.type === "item.completed" && event.item?.type === "agent_message" && event.item.text) {
      emit({kind: "text", text: event.item.text});
      answered = true;
    }
    if (event.type === "turn.completed") {
      complete = true;
      const u = event.usage;
      if (u) emit({kind:"usage", usage:{prompt_tokens:u.input_tokens,completion_tokens:u.output_tokens,cached_tokens:u.cached_input_tokens}});
    }
  }
  const [code] = await end;
  if (code !== 0 || !complete || !answered) throw new Error("incomplete");
  emit({kind:"done"});
} catch {
  emit({kind:"error",message:"Codex CLI 未完成本机 Responses 请求"});
  process.exitCode = 1;
} finally {
  lines.close();
  if (codexHome) await rm(codexHome, {recursive:true, force:true});
}
