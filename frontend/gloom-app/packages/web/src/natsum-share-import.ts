import type {IPlatformService} from "@gloom/shared";
import {isSafeConversationShareCode} from "./share/conversationSharePreviewClient.js";

/** Real website navigation is replayed when the original Root attaches. Keep
 * the URL pending through auth/restoration/reloads until the import commits. */
export function withNatsumShareImportPlatform(base:IPlatformService):IPlatformService {
  const onShareImport:NonNullable<IPlatformService["onShareImport"]>=listener=>{
    let active=true;
    const dispose=base.onShareImport?.(listener);
    const code=new URL(window.location.href).searchParams.get("import-share");
    if(code&&isSafeConversationShareCode(code))queueMicrotask(()=>{if(active)listener({shareCode:code});});
    return ()=>{active=false;dispose?.();};
  };
  return new Proxy(base,{get(target,key,receiver){return key==="onShareImport"?onShareImport:Reflect.get(target,key,receiver);}});
}

export function completeNatsumShareImport(code:unknown):void {
  if(typeof code!=="string")return;
  const url=new URL(window.location.href);
  if(url.searchParams.get("import-share")!==code)return;
  url.searchParams.delete("import-share");
  window.history.replaceState(window.history.state,"",url);
}
