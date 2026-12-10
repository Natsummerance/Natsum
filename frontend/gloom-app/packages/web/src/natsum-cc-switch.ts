// cc-switch 式内置内核供应商切换的 Host 侧传输：/v1/natsum/cc-switch 的 list/switch。
// 类型契约与 packages/ui 的 NatsumIntegration.ccSwitch 一致；服务层持久化在
// data_root/cc-switch.json，由 backend/natsum-service/cc_switch.py 实现。
import type { NatsumCcSwitchService, NatsumCcSwitchState } from "../../ui/src/NatsumIntegration.js";
import { natsumPath, natsumCredentials } from "./natsum-chat.js";
import { workspaceHeaders } from "./natsum-workspace.js";

async function request(body: Record<string, unknown>): Promise<NatsumCcSwitchState> {
  const response = await fetch(natsumPath("/v1/natsum/cc-switch"), {
    method: "POST",
    credentials: natsumCredentials(),
    cache: "no-store",
    redirect: "error",
    headers: { "Content-Type": "application/json", ...workspaceHeaders(), "X-Natsum-Intent": "1" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
  const result = (await response.json().catch(() => null)) as
    | { value?: NatsumCcSwitchState; error?: { message?: string } }
    | null;
  if (!response.ok || !result?.value) {
    throw new Error(result?.error?.message || "供应商切换请求失败");
  }
  return result.value;
}

export function createCcSwitchService(): NatsumCcSwitchService {
  return {
    list: () => request({ op: "list" }),
    switch: (kernel, provider) => request({ op: "switch", kernel, provider }),
  };
}