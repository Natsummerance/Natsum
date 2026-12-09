import type { AppControlNavigationPort } from "@gloom/services/node";
import { z } from "zod";
export declare const APP_NAVIGATION_IPC = "gloom:app-control-navigation";
export declare const appNavigationHostMessageSchema: z.ZodDiscriminatedUnion<[z.ZodObject<{
    type: z.ZodLiteral<"app-navigation-open">;
    requestId: z.ZodString;
    uiTarget: z.ZodOptional<z.ZodString>;
    target: z.ZodObject<{
        workspacePath: z.ZodString;
        workspaceIdentity: z.ZodOptional<z.ZodString>;
        taskId: z.ZodString;
    }, z.core.$strict>;
}, z.core.$strict>, z.ZodObject<{
    type: z.ZodLiteral<"app-navigation-cancel">;
    requestId: z.ZodString;
}, z.core.$strict>], "type">;
export declare const appNavigationResultMessageSchema: z.ZodObject<{
    type: z.ZodLiteral<"app-navigation-result">;
    requestId: z.ZodString;
    result: z.ZodObject<{
        status: z.ZodEnum<{
            opened: "opened";
            unavailable: "unavailable";
        }>;
        uiTarget: z.ZodOptional<z.ZodString>;
        reason: z.ZodOptional<z.ZodString>;
    }, z.core.$strict>;
}, z.core.$strict>;
export declare const appNavigationRendererMessageSchema: z.ZodDiscriminatedUnion<[z.ZodObject<{
    type: z.ZodLiteral<"open">;
    requestId: z.ZodString;
    generation: z.ZodString;
    target: z.ZodObject<{
        workspacePath: z.ZodString;
        workspaceIdentity: z.ZodOptional<z.ZodString>;
        taskId: z.ZodString;
    }, z.core.$strict>;
}, z.core.$strict>, z.ZodObject<{
    type: z.ZodLiteral<"cancel">;
    requestId: z.ZodString;
    generation: z.ZodString;
}, z.core.$strict>], "type">;
export declare const appNavigationRendererIpcSchema: z.ZodDiscriminatedUnion<[z.ZodObject<{
    type: z.ZodLiteral<"register">;
    generation: z.ZodString;
}, z.core.$strict>, z.ZodObject<{
    type: z.ZodLiteral<"unregister">;
    generation: z.ZodString;
}, z.core.$strict>, z.ZodObject<{
    type: z.ZodLiteral<"result">;
    generation: z.ZodString;
    requestId: z.ZodString;
    result: z.ZodObject<{
        status: z.ZodEnum<{
            opened: "opened";
            unavailable: "unavailable";
        }>;
        uiTarget: z.ZodOptional<z.ZodString>;
        reason: z.ZodOptional<z.ZodString>;
    }, z.core.$strict>;
}, z.core.$strict>], "type">;
export type AppNavigationOpenInput = Parameters<AppControlNavigationPort["openSession"]>[0];
export type AppNavigationResult = Awaited<ReturnType<AppControlNavigationPort["openSession"]>>;
import type { AppNavigationTarget } from "@gloom/shared";
export type { AppNavigationTarget } from "@gloom/shared";
export type AppNavigationHostMessage = {
    type: "app-navigation-open";
    requestId: string;
    uiTarget?: string;
    target: AppNavigationTarget;
} | {
    type: "app-navigation-cancel";
    requestId: string;
};
export interface AppNavigationResultMessage {
    type: "app-navigation-result";
    requestId: string;
    result: AppNavigationResult;
}
export interface AppNavigationSource {
    reply(message: AppNavigationResultMessage): void;
}
export type AppNavigationRendererMessage = {
    type: "open";
    requestId: string;
    generation: string;
    target: AppNavigationTarget;
} | {
    type: "cancel";
    requestId: string;
    generation: string;
};
export interface AppNavigationRendererResult {
    requestId: string;
    generation: string;
    result: AppNavigationResult;
}
export interface AppControlNavigationBridge extends AppControlNavigationPort {
    receive(message: AppNavigationResultMessage): void;
    dispose(): void;
}
export interface AppControlNavigationWindow {
    register(generation: string): void;
    unregister(generation: string): void;
    open(source: AppNavigationSource, message: Extract<AppNavigationHostMessage, {
        type: "app-navigation-open";
    }>): void;
    cancel(source: AppNavigationSource, requestId: string): void;
    complete(message: AppNavigationRendererResult): void;
    detach(source: AppNavigationSource): void;
    invalidate(): void;
    dispose(): void;
}
//# sourceMappingURL=contract.d.ts.map