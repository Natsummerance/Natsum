import {fileURLToPath} from 'node:url';
const originalPlatform=fileURLToPath(new URL('../../frontend/gloom-app/packages/desktop/src/renderer/src/desktopPlatform.ts',import.meta.url));
const originalServices=fileURLToPath(new URL('./renderer-service-ports.mjs',import.meta.url));

/** Apply only to the separate Electron renderer, never the Swift/Web build. */
export function natsumOriginalDesktopPlatformPlugin(){
 return {name:'natsum-original-electron-platform',enforce:'pre',
  transform(code,id){
   if(id.replaceAll('\\','/').split('?')[0].endsWith('/packages/web/src/natsum-offline.tsx')){
    const marker='services: connected, models, catalog, preferences, info, featureMethods, providerSettingsNative,';
    if(!code.includes(marker)||code.indexOf(marker)!==code.lastIndexOf(marker))throw Error('Review original Natsum service composition before building Electron');
    return {code:'import {withOriginalElectronHostServices} from '+JSON.stringify(originalServices)+';\n'+code.replace(marker,'services: withOriginalElectronHostServices(connected), models, catalog, preferences, info, featureMethods, providerSettingsNative,'),map:null};
   }
   if(!id.replaceAll('\\','/').split('?')[0].endsWith('/packages/web/src/natsum-native-platform.ts'))return;
   const marker='export function createNatsumNativePlatform(base:IPlatformService):IPlatformService {';
   if(!code.includes(marker)||code.indexOf(marker)!==code.lastIndexOf(marker))throw Error('Review original Natsum platform entry before building Electron');
   return {code:'import {createDesktopPlatform as createOriginalNatsumDesktopPlatform} from '+JSON.stringify(originalPlatform)+';\n'+
    code.replace(marker,marker+'\n  if(typeof window!=="undefined" && "gloom" in window)return createOriginalNatsumDesktopPlatform({isLocalDevelopmentRuntime:import.meta.env.DEV});'),map:null};
  }};
}
