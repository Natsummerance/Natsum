import type { AppNavigationRendererMessage, AppNavigationRendererResult, AppNavigationResult, AppNavigationTarget } from "#src/app-control-navigation/contract.js";
export declare function registerAppControlNavigationHandler(transport: {
    subscribe(handler: (message: AppNavigationRendererMessage) => void): () => void;
    register(generation: string): void;
    unregister(generation: string): void;
    reply(message: AppNavigationRendererResult): void;
}, handler: (target: AppNavigationTarget, signal: AbortSignal) => Promise<AppNavigationResult>, generation: string): () => void;
//# sourceMappingURL=rendererBridge.d.ts.map