import type { GloomAutomationBotDeliveryTarget } from "@gloom/shared";
interface CronBotDeliveryRepo {
    getBotDeliveryTarget(automationId: string, workspaceKey?: string): Promise<GloomAutomationBotDeliveryTarget | undefined>;
}
interface CronBotDeliveryService {
    watchAutomationRun(params: {
        target: GloomAutomationBotDeliveryTarget;
        runId?: string;
        taskId: string;
        workspacePath: string;
        workspaceIdentity?: string;
    }): Promise<void>;
}
/**
 * 在 prompt 派发前完成 Bot 终态订阅，避免快速任务先完成、后注册 listener 而漏回推。
 */
export declare function watchCronRunBotDelivery(params: {
    automationId: string;
    runId?: string;
    workspaceKey: string;
    workspacePath: string;
    workspaceIdentity?: string;
    taskId: string;
    repo: CronBotDeliveryRepo;
    botsService: CronBotDeliveryService;
}): Promise<boolean>;
export {};
//# sourceMappingURL=cronBotDelivery.d.ts.map