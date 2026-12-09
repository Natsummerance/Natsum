import { z } from "zod";
export const APP_NAVIGATION_IPC = "gloom:app-control-navigation";
const identifier = z.string().min(1).max(4096);
const targetSchema = z.strictObject({
    workspacePath: identifier,
    workspaceIdentity: identifier.optional(),
    taskId: identifier,
});
const resultSchema = z.strictObject({
    status: z.enum(["opened", "unavailable"]),
    uiTarget: identifier.optional(),
    reason: z.string().optional(),
});
export const appNavigationHostMessageSchema = z.discriminatedUnion("type", [
    z.strictObject({
        type: z.literal("app-navigation-open"),
        requestId: identifier,
        uiTarget: identifier.optional(),
        target: targetSchema,
    }),
    z.strictObject({ type: z.literal("app-navigation-cancel"), requestId: identifier }),
]);
export const appNavigationResultMessageSchema = z.strictObject({
    type: z.literal("app-navigation-result"),
    requestId: identifier,
    result: resultSchema,
});
export const appNavigationRendererMessageSchema = z.discriminatedUnion("type", [
    z.strictObject({
        type: z.literal("open"),
        requestId: identifier,
        generation: identifier,
        target: targetSchema,
    }),
    z.strictObject({ type: z.literal("cancel"), requestId: identifier, generation: identifier }),
]);
export const appNavigationRendererIpcSchema = z.discriminatedUnion("type", [
    z.strictObject({ type: z.literal("register"), generation: identifier }),
    z.strictObject({ type: z.literal("unregister"), generation: identifier }),
    z.strictObject({
        type: z.literal("result"),
        generation: identifier,
        requestId: identifier,
        result: resultSchema,
    }),
]);
//# sourceMappingURL=contract.js.map