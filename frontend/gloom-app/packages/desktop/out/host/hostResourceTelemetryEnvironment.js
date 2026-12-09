import { createHash } from "node:crypto";
import { buildRemoteEnvironmentKey } from "@gloom/shared";
/** 同规格远端环境不能合并；只传规范环境身份的哈希，原始地址不进入遥测旁路。 */
export function resolveResourceTelemetryEnvironmentKey(target, serverId) {
    const environment = target.kind === "server" && serverId ? { ...target, serverId } : target;
    return createHash("sha256").update(buildRemoteEnvironmentKey(environment)).digest("hex");
}
//# sourceMappingURL=hostResourceTelemetryEnvironment.js.map