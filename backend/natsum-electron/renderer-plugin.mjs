import {fileURLToPath} from 'node:url';
import {updateLabels} from './update-copy.mjs';
const originalPlatform=fileURLToPath(new URL('../../frontend/gloom-app/packages/desktop/src/renderer/src/desktopPlatform.ts',import.meta.url));
const originalServices=fileURLToPath(new URL('./renderer-service-ports.mjs',import.meta.url));

/** Apply only to the separate Electron renderer, never the Swift/Web build. */
export function natsumOriginalDesktopPlatformPlugin(){
 return {name:'natsum-original-electron-platform',enforce:'pre',
  transform(code,id){
   const file=id.replaceAll('\\','/').split('?')[0];
   const replace=(marker,value)=>{
    const result=code.replace(marker,value);
    if(result===code)throw Error('Review native update binding in '+file);
    return {code:result,map:null};
   };
   if(file.endsWith('/packages/ui/src/lib/productDocs.ts'))
    return replace('"https://gloom.ai/docs"','"https://github.com/Natsummerance/Natsum#readme"');
   // 只启用 Gloom 的发布版更新菜单，不打开其他商业服务或预览渠道。
   if(file.endsWith('/packages/ui/src/lib/desktopUpdateMenu.ts'))
    return replace('return flavor === "production";','return true;');
   if(file.endsWith('/packages/ui/src/settingsPageHelpers.tsx'))
    return replace(/<SettingsRow\s+searchId="settings\.receivePreviewUpdates"[\s\S]+?\/>\s*}\s*\/>/,'');
   if(file.endsWith('/packages/ui/src/settings-search/settingsSearchIndex.ts'))
    return replace(/\{\s*id: "settings\.receivePreviewUpdates",[^{}]*},/,'');
   const locale=file.match(/\/packages\/ui\/src\/i18n\/locales\/([a-z]{2}-[A-Z]{2})\.ts$/)?.[1];
   if(locale){
    const labels=JSON.stringify(updateLabels(locale));
    const mac=JSON.stringify(updateLabels(locale,true)['settings.autoDownloadAndInstallUpdatesDescription']);
    return replace(/export default (\w+);/,
     'export default {...$1,...'+labels+',...(typeof navigator!=="undefined" && /Macintosh/.test(navigator.userAgent)?{"settings.autoDownloadAndInstallUpdatesDescription":'+mac+'}:{})};');
   }
   if(file.endsWith('/packages/web/src/natsum-offline.tsx')){
    const marker='services: connected, models, catalog, preferences, info, featureMethods, providerSettingsNative,';
    if(!code.includes(marker)||code.indexOf(marker)!==code.lastIndexOf(marker))throw Error('Review original Natsum service composition before building Electron');
    return {code:'import {withOriginalElectronHostServices} from '+JSON.stringify(originalServices)+';\n'+code.replace(marker,'services: withOriginalElectronHostServices(connected), models, catalog, preferences, info, featureMethods, providerSettingsNative,'),map:null};
   }
   if(!file.endsWith('/packages/web/src/natsum-native-platform.ts'))return;
   const marker='export function createNatsumNativePlatform(base:IPlatformService):IPlatformService {';
   if(!code.includes(marker)||code.indexOf(marker)!==code.lastIndexOf(marker))throw Error('Review original Natsum platform entry before building Electron');
   return {code:'import {createDesktopPlatform as createOriginalNatsumDesktopPlatform} from '+JSON.stringify(originalPlatform)+';\n'+
    // Natsum 只打包一个页面。复用 UpdateStatusButton 自带的内嵌对话框，不能打开不存在的 update-status 页面。
    code.replace(marker,marker+'\n  if(typeof window!=="undefined" && "gloom" in window)return {...createOriginalNatsumDesktopPlatform({isLocalDevelopmentRuntime:import.meta.env.DEV}),openUpdateStatusWindow:undefined};'),map:null};
  }};
}
