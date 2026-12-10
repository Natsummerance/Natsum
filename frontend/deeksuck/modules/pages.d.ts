export interface PageContext {signal:AbortSignal;user:unknown;navigate(page:string):void}
export function overviewPage(ctx:PageContext):HTMLElement;
export function usagePage(ctx:PageContext):HTMLElement;

