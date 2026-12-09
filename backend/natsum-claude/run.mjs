// Use the pinned Claude Agent SDK shipped with the independent ACP adapter.
import { query } from "@anthropic-ai/claude-agent-sdk";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { kernelUrl } from "../natsum-mcp/kernel-url.mjs";
const emit = value => process.stdout.write(JSON.stringify(value) + "\n");
const { NATSUM_OPENAI_BASE_URL: base, NATSUM_OPENAI_API_KEY: key } = process.env;
const lines = createInterface({input:process.stdin});
try {
  const {value:raw} = await lines[Symbol.asyncIterator]().next();
  const input = JSON.parse(raw);
  if (!/^http:\/\/127\.0\.0\.1:\d+\/v1$/.test(base) || !key) throw new Error("relay");
  const mcp = kernelUrl()?.href;
  const options = {
    pathToClaudeCodeExecutable: fileURLToPath(new URL(`./node_modules/@anthropic-ai/claude-agent-sdk-${process.platform}-${process.arch}/claude`, import.meta.url)),
    cwd: process.cwd(), settingSources: [],
    settings:input.nativeHooks && Object.keys(input.nativeHooks).length ? {hooks:input.nativeHooks} : undefined, persistSession: false, strictMcpConfig: true,
    mcpServers: mcp ? {natsum:{type:"http", url:mcp, timeout:600000}} : {},
    // The only tools available to Claude come from this turn's Natsum MCP server.
    // Its execution layer owns the real filesystem/MCP approval and cancellation.
    tools: [], allowedTools: mcp ? ["mcp__natsum__*"] : [], permissionMode:input.planMode?"plan":"dontAsk", maxTurns:mcp ? 20 : 1, includePartialMessages:true, model:input.model,
    env: {...process.env, ANTHROPIC_BASE_URL:base.slice(0,-3), ANTHROPIC_API_KEY:key,
      ENABLE_TOOL_SEARCH:"false", CLAUDE_CONFIG_DIR:process.env.HOME, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:"1",
      CLAUDE_CODE_DISABLE_AUTO_MEMORY:"1", DISABLE_AUTOUPDATER:"1", DISABLE_TELEMETRY:"1",
      DISABLE_ERROR_REPORTING:"1", CLAUDE_CODE_DISABLE_BACKGROUND_TASKS:"1",
      ANTHROPIC_MODEL:input.model, ANTHROPIC_SMALL_FAST_MODEL:input.model, CLAUDE_CODE_MAX_RETRIES:"0"},
  };
  let answered = false, completed = false;
  for await (const message of query({prompt:input.messages.at(-1).content,options})) {
    if (message.type === "stream_event" && message.event?.type === "content_block_delta") {
      const delta = message.event.delta;
      if (delta.type === "text_delta" && delta.text) { emit({kind:"text",text:delta.text}); answered = true; }
      if (delta.type === "thinking_delta" && delta.thinking) emit({kind:"reasoning",text:delta.thinking});
    }
    if (message.type === "result" && message.subtype === "success" && !message.is_error) {
      if (!answered && message.result) { emit({kind:"text",text:message.result}); answered = true; }
      const u = message.usage;
      if (u) emit({kind:"usage",usage:{prompt_tokens:u.input_tokens > 0 ? u.input_tokens : undefined,completion_tokens:u.output_tokens,cached_tokens:u.cache_read_input_tokens}});
      completed = true;
    }
  }
  if (!completed || !answered) throw new Error("incomplete");
  emit({kind:"done"});
} catch {
  emit({kind:"error",message:"Claude Agent SDK 未完成本机 Messages 请求"});
  process.exitCode = 1;
} finally { lines.close(); }
