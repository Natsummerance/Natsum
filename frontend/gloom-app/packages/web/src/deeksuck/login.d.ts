export interface DeekSuckUser {id: string | number; username: string; role: string}
export function mountLogin(container: HTMLElement, api: (path: string, init: {body: object}) => Promise<unknown>, onUser: (user: DeekSuckUser) => void, options?:{initialize?:boolean}): void;
