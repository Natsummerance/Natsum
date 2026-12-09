declare module "@natsum/frontend-protocol" {
  interface Client {
    call(operation: string, request: unknown, options?: {signal?: AbortSignal}): Promise<unknown>;
  }
  export function createNatsumClient(transport: {call(operation: string, request: unknown, options: {signal?: AbortSignal}): Promise<unknown>}): Client;
  export function createGloomFileAdapter(client: Client, codecs: Record<string, {operation: string; request: (arg: any) => unknown; response: (value: any) => any}>): Record<string, (arg: any) => Promise<any>>;
}
