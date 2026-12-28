// Narrow build transforms at the original Main/Host composition seams. Source
// files stay unchanged. Unknown source drift fails the build instead of leaving
// an original cloud/storage graph silently active.
const runtime='natsum-electron-original-runtime-ports';
export function transformOriginalElectronSource(ts,source,path){
 const name=path.replaceAll('\\','/');
 const host=name.endsWith('/desktop/src/host/index.ts'),main=name.endsWith('/desktop/src/main/index.ts');
 const updater=name.endsWith('/desktop/src/main/autoUpdater.ts');
 const fileManager=name.endsWith('/desktop/src/main/desktopMainIpcHelpers.ts');
 const appMenu=name.endsWith('/desktop/src/main/desktopApplicationMenu.ts');
 const commands=name.endsWith('/desktop/src/main/desktopCommandHandlers.ts');
 const tray=name.endsWith('/desktop/src/main/desktopTray.ts');
 const about=name.endsWith('/desktop/src/main/about.ts');
 const architecture=name.endsWith('/desktop/src/main/desktopArchitectureGuard.ts');
 const updateMenu=appMenu||commands||tray;
 const processHost=name.endsWith('/desktop/src/main/desktopHostProcess.ts');
 const chrome=name.endsWith('/desktop/src/main/desktopWindowChrome.ts');
 const remoteCdn=name.endsWith('/desktop/src/main/desktopRuntimeEnv.ts');
 const visibility=name.includes('/desktop/src/main/')&&/\.(?:show|showInactive|focus)\(/.test(source);
 const deepLink=['desktopOAuthDeepLink.ts','desktopDeepLinkUrl.ts','desktopLinuxDeepLinkRegistration.ts'].some(file=>name.endsWith('/main/'+file));
 const tools=name.includes('/desktop/src/preinstalled-tools/');
 const toolProcess=tools&&name.endsWith('/process.ts');
 const playwright=name.endsWith('/main/browserView/playwrightInjectedScriptSource.ts');
 const early=['desktopDataBaseDirBootstrap.ts','desktopChromiumHardwareAccelerationBootstrap.ts'].some(file=>name.endsWith('/main/'+file));
 if(!host&&!main&&!processHost&&!chrome&&!remoteCdn&&!early&&!visibility&&!deepLink&&!tools&&!playwright&&!updater&&!updateMenu&&!fileManager&&!about&&!architecture)return source;
 const input=ts.createSourceFile(path,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TS),counts={};
 const mark=key=>{counts[key]=(counts[key]??0)+1;};
 const synthetic=node=>{ts.setTextRange(node,{pos:-1,end:-1});ts.forEachChild(node,child=>{synthetic(child);});return node;};
 const expression=text=>synthetic(ts.createSourceFile('adapter.ts','const value='+text+';',ts.ScriptTarget.Latest,true,ts.ScriptKind.TS).statements[0].declarationList.declarations[0].initializer);
 const statement=text=>synthetic(ts.createSourceFile('adapter.ts',text,ts.ScriptTarget.Latest,true,ts.ScriptKind.TS).statements[0]);
 const renamed=host?{createLocalServices:'createNatsumOriginalLocalServices',getPluginUserOptionsReader:'getNatsumOriginalUserOptionsReader',disposeServiceResources:'disposeNatsumOriginalServices',disposeServiceResourcesAndWait:'disposeNatsumOriginalServicesAndWait',createHostDatabaseStartup:'createNatsumHostDatabaseStartup'}:
  main?{createSettingService:'createNatsumOriginalSettingService',createCredentialService:'createNatsumOriginalCredentialService',resolveStartupWindowBootstrap:'natsumStartupWindowBootstrap',loadHostProcessEnvFromLocalFiles:'natsumHostProcessEnvironment',createElectronDesktopContextPromptConfigFetcher:'createUnconfiguredOriginalClientConfigFetcher',awaitFirstHostSpawnDecision:'natsumAwaitHostAccountReady'}:toolProcess?{createSettingService:'createNatsumOriginalSettingService'}:{};
 const imports=new Set(Object.values(renamed));
 if(updater)for(const key of ['createNatsumUpdates','isNatsumRendererUrl','natsumUpdateLabels'])imports.add(key);
 const transformed=ts.transform(input,[context=>{
  const visit=node=>{
   if((commands||architecture)&&ts.isFunctionDeclaration(node)){
    const key=node.name?.text;
    if((commands&&key==='resolveChangelogUrl')||(architecture&&key==='resolveArchitectureDownloadUrl')){
     mark('release-url');
     const url='https://github.com/Natsummerance/Natsum/releases'+(architecture?'/latest':'');
     return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,
      context.factory.createBlock([statement('return '+JSON.stringify(url)+';')],true));
    }
   }
   // A translated Windows build is already the supported x64 package.
   // Only Rosetta users have an alternative native installer.
   if(architecture&&ts.isBinaryExpression(node)&&node.getText(input)==='platform !== "darwin" && platform !== "win32"'){
    mark('translation');return expression('platform!=="darwin"');
   }
   if(about&&ts.isStringLiteral(node)&&['Gloom Desktop App','关于 Gloom','About Gloom'].includes(node.text)){
    mark('about-name');return context.factory.createStringLiteral(node.text.replace('Gloom Desktop App','Natsum').replace('Gloom','Natsum'));
   }
   if(about&&ts.isCallExpression(node)&&node.expression.getText(input)==='createCustomAboutDialogHtml'){
    mark('about-icon');imports.add('natsumAboutArtwork');
    return expression('await natsumAboutArtwork('+node.getText(input)+',iconPath)');
   }
   if((appMenu||tray)&&ts.isCallExpression(node)&&['getLabel(desktopMenuMessageIds.helpAbout)','getLabel(desktopMenuMessageIds.trayOpenGloom)'].includes(node.getText(input))){
    mark('product-label');return expression(node.getText(input)+'.replaceAll("Gloom","Natsum")');
   }
   if(commands&&ts.isCallExpression(node)&&node.expression.getText(input)==='openChangelog'){
    mark('release-entry');return expression('openChangelog(options.currentApplicationLocale)');
   }
   if(main&&ts.isCallExpression(node)&&node.expression.getText(input)==='createDesktopHelpConfigReader'){
    // Keep Gloom's native issue form backed by Natsum. No upstream account lookup.
    mark('help-source');return expression('async()=>({feedback_use_external_form:false})');
   }
   // Only change Reveal. The separate, explicit Open command keeps its original safeguards.
   if(fileManager&&ts.isIfStatement(node)&&node.expression.getText(input)==='process.platform === "darwin"'&&
      node.thenStatement.getText(input).includes('openDarwinPathInFileManager(target, logger)')&&
      ts.findAncestor(node,ts.isFunctionDeclaration)?.name?.text==='openPathInFileManager'){
    mark('reveal-finder');return undefined;
   }
   if(fileManager&&ts.isCallExpression(node)&&node.getText(input)==='shell.openPath(target)'&&
      ts.findAncestor(node,ts.isFunctionDeclaration)?.name?.text==='openPathInFileManager'){
    mark('reveal-file');imports.add('natsumRevealPath');return expression('natsumRevealPath(shell,target)');
   }
   // Gloom 的 production 身份会连带开启远程强更。只接通菜单和托盘里的更新入口，
   // 保持原生菜单、状态分发和内嵌弹窗，更新目录及下载则只由 Natsum 主进程持有。
   if(updateMenu&&ts.isBinaryExpression(node)&&node.getText(input)==='GLOOM_PRODUCT_FLAVOR === "production"'){
    mark('update-menu');return expression('app.isPackaged');
   }
   if(updater&&ts.isFunctionDeclaration(node)){
    const replacements={
     initAutoUpdater:'return natsumUpdates.initialize(options.settingService);',
     checkForUpdateMenuClick:'void natsumUpdates.manual(originWindow ?? undefined);',
     refreshAutoUpdaterReleaseChannel:'return natsumUpdates.check();',
    };
    const key=node.name?.text;
    if(Object.hasOwn(replacements,key)){
     mark(key);
     return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,
      context.factory.createBlock([statement(replacements[key])],true));
    }
    if(key==='getMenuItemLabel'){
     mark('update-label');
     return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,
      context.factory.updateBlock(node.body,[statement('if(state.kind==="update-downloaded")return natsumUpdateLabels(menuLocale)["desktopMenu.help.restartToUpdate"].replace("{version}",state.version);'),...node.body.statements]));
    }
   }
   if(updater&&ts.isExpressionStatement(node)&&node.expression.getText(input)==='ensureAutoUpdatePollInterval()'){
    mark('update-poll');return undefined;
   }
   if(deepLink&&ts.isStringLiteral(node)){
    const values={'gloom':'natsum','gloom.desktop':'natsum.desktop','x-scheme-handler/gloom':'x-scheme-handler/natsum','Comment=Gloom Desktop App':'Comment=Natsum Desktop App'};
    if(values[node.text])return context.factory.createStringLiteral(values[node.text]);
   }
   if(deepLink&&ts.isRegularExpressionLiteral(node)&&node.text.includes('\\bgloom:'))return context.factory.createRegularExpressionLiteral(node.text.replace('\\bgloom:','\\bnatsum:'));
   if(deepLink&&ts.isFunctionDeclaration(node)&&node.name?.text==='registerDeepLinkProtocol')return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,context.factory.updateBlock(node.body,[statement('if(process.env.NATSUM_ELECTRON_OWNER_FIXTURE)return;'),...node.body.statements.map(value=>ts.visitNode(value,visit))]));
   if(host&&ts.isVariableStatement(node)&&node.declarationList.declarations.some(row=>row.initializer&&ts.isCallExpression(row.initializer)&&row.initializer.expression.getText(input)==='createSettingServiceWithMigrations')){
    mark('settings-migration-owner');imports.add('createNatsumOriginalSettingService');return statement('const settingService=createNatsumOriginalSettingService();');
   }
   if(host&&ts.isShorthandPropertyAssignment(node)&&['prepareLegacyAccountConnections','setWorkspaceProjection'].includes(node.name.text))return undefined;
   // The owner already registered Natsum's profile/device-sync-state.json.
   // A second state file under .gloom/v2 would hide prior synchronization results.
   if(host&&ts.isExpressionStatement(node)&&ts.isCallExpression(node.expression)){
    const call=node.expression;
    if(call.expression.getText(input)==='services.register'&&call.arguments[0]?.getText(input)==='IDeviceSyncStateService'
       &&ts.isCallExpression(call.arguments[1])&&call.arguments[1].expression.getText(input)==='createDeviceSyncStateService'){
     mark('sync-state-owner');return undefined;
    }
   }
   if(main&&ts.isShorthandPropertyAssignment(node)&&node.name.text==='awaitFirstHostSpawnDecision')return context.factory.createPropertyAssignment(node.name,context.factory.createIdentifier('natsumAwaitHostAccountReady'));
   if(ts.isExpressionStatement(node)){
    const text=node.expression.getText(input);
    if(host&&text==='desktopDataBaseDirMigration = migrateDesktopDataBaseDir'){mark('data-root-owner');return undefined;}
    if(main&&(text.startsWith('desktopContextPromptRollout = createDesktopContextPromptRollout(')||text==='webRemoteControlManager.startNotifications()')){mark('cloud-startup');return undefined;}
    if(main&&ts.isCallExpression(node.expression)&&['onLocalDatabaseStartupReady','installFinderOpenFolderWorkflow','installWindowsOpenFolderContextMenu'].includes(node.expression.expression.getText(input))){mark('startup-owner');return undefined;}
    if(main&&ts.isAwaitExpression(node.expression)&&ts.isCallExpression(node.expression.expression)&&node.expression.expression.expression.getText(input)==='installWindowsOpenFolderContextMenu'){mark('startup-owner');return undefined;}
   }
   if(host&&ts.isNewExpression(node)&&['AutomationRepo','OffPeakTaskRepo'].includes(node.expression.getText(input))){
    mark('repository-owner');imports.add('createNatsumOriginalRepository');return expression(`createNatsumOriginalRepository('${node.expression.getText(input)==='AutomationRepo'?'automationRepository':'offPeakRepository'}')`);
   }
   if(name.includes('/desktop/src/main/')&&ts.isNewExpression(node)&&node.expression.getText(input)==='BrowserWindow'&&node.arguments?.length){
    imports.add('natsumFixtureWindowOptions');
    return context.factory.updateNewExpression(node,node.expression,node.typeArguments,[context.factory.createCallExpression(context.factory.createIdentifier('natsumFixtureWindowOptions'),undefined,[ts.visitNode(node.arguments[0],visit)])]);
   }
   if(processHost&&ts.isFunctionDeclaration(node)&&node.name?.text==='loadWindow'){
    mark('renderer-url');imports.add('natsumRendererUrl');
    // Keep every original bootstrap query/launch mark, only change its final
    // renderer load to the verified canonical owner's same-origin static asset.
    const statements=node.body.statements,cut=statements.findIndex(value=>ts.isIfStatement(value)&&value.expression.getText(input).includes('app.isPackaged'));
    if(cut<0)throw Error('Original loadWindow renderer seam changed');
    return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,context.factory.createBlock([...statements.slice(0,cut),statement('return win.loadURL(natsumRendererUrl(page,query));')],true));
   }
   if(chrome&&ts.isFunctionDeclaration(node)&&node.name?.text==='isAppOriginMainWindowUrl'){
    mark('renderer-trust');imports.add('isNatsumRendererUrl');return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,context.factory.createBlock([statement('return isNatsumRendererUrl(url);')],true));
   }
   if(remoteCdn&&ts.isFunctionDeclaration(node)&&node.name?.text==='resolveRemoteCdnBaseUrls'){
    mark('source-release-owner');imports.add('natsumRemoteReleaseRoots');return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,context.factory.createBlock([statement('return natsumRemoteReleaseRoots();')],true));
   }
   if(tools&&ts.isFunctionDeclaration(node)&&node.name?.text==='resolvePreinstalledToolsCdnBaseUrls'){
    imports.add('natsumPreinstalledReleaseRoots');return context.factory.updateFunctionDeclaration(node,node.modifiers,node.asteriskToken,node.name,node.typeParameters,node.parameters,node.type,context.factory.createBlock([statement('return natsumPreinstalledReleaseRoots();')],true));
   }
   if(early&&ts.isParameter(node)&&node.name.getText(input)==='homePath'){
    mark('early-profile');return context.factory.updateParameterDeclaration(node,node.modifiers,node.dotDotDotToken,node.name,node.questionToken,node.type,expression('process.env.GLOOM_DATA_BASE_DIR!'));
   }
   if(ts.isCallExpression(node)){
    const called=node.expression.getText(input);
    if(playwright&&called==='createRequire'){
     mark('original-playwright-package');imports.add('createNatsumOriginalSourceRequire');
     return context.factory.updateCallExpression(node,context.factory.createIdentifier('createNatsumOriginalSourceRequire'),node.typeArguments,node.arguments);
    }
    if(main&&called==='installPluginSandboxHost'){
     const options=node.arguments[0];if(!options||!ts.isObjectLiteralExpression(options))throw Error('Original Main sandbox asset seam changed');
     const properties=options.properties.map(property=>ts.isPropertyAssignment(property)&&property.name.getText(input)==='rendererDir'?context.factory.updatePropertyAssignment(property,property.name,expression('join(import.meta.dirname,"../sandbox-renderer")')):ts.visitNode(property,visit));
     return context.factory.updateCallExpression(node,node.expression,node.typeArguments,[context.factory.updateObjectLiteralExpression(options,properties)]);
    }
    if(tools&&called==='fork'&&node.arguments[0]?.kind===ts.SyntaxKind.TrueKeyword)return context.factory.updateCallExpression(node,node.expression,node.typeArguments,[context.factory.createFalse(),...node.arguments.slice(1)]);
    if(host&&called==='parentPort.on'&&node.arguments[0]?.text==='message'){
     imports.add('acceptNatsumAccountContextMessage');
     const callback=node.arguments[1];if(!ts.isArrowFunction(callback)||!ts.isBlock(callback.body)||callback.parameters[0]?.name.getText(input)!=='e')throw Error('Original Window Host parentPort seam changed');
     const body=context.factory.updateBlock(callback.body,[statement('if(acceptNatsumAccountContextMessage(e.data))return;'),...callback.body.statements.map(value=>ts.visitNode(value,visit))]);
     return context.factory.updateCallExpression(node,node.expression,node.typeArguments,[node.arguments[0],context.factory.updateArrowFunction(callback,callback.modifiers,callback.typeParameters,callback.parameters,callback.type,callback.equalsGreaterThanToken,body)]);
    }
    if(processHost&&called==='electronUtilityProcess.fork'){
     imports.add('trackNatsumWindowHostAccount');
     return context.factory.createCallExpression(context.factory.createIdentifier('trackNatsumWindowHostAccount'),undefined,[context.factory.updateCallExpression(node,node.expression,node.typeArguments,node.arguments.map(value=>ts.visitNode(value,visit)))]);
    }
    if(visibility&&ts.isPropertyAccessExpression(node.expression)&&['show','showInactive','focus'].includes(node.expression.name.text)){
     imports.add('natsumFixtureVisibility');return context.factory.createCallExpression(context.factory.createIdentifier('natsumFixtureVisibility'),undefined,[context.factory.createArrowFunction(undefined,undefined,[],undefined,context.factory.createToken(ts.SyntaxKind.EqualsGreaterThanToken),node)]);
    }
    if(main&&called==='setDataBaseDir'&&node.arguments[0]?.getText(input)==='bootstrapSettings.dataBaseDir'){
     imports.add('assertNatsumDataBaseDir');return context.factory.updateCallExpression(node,context.factory.createIdentifier('assertNatsumDataBaseDir'),node.typeArguments,node.arguments);
    }
    if(main&&called==='captureLoginShellEnvSnapshot'){
     imports.add('natsumCaptureLoginShellEnvironment');return expression('natsumCaptureLoginShellEnvironment(captureLoginShellEnvSnapshot,'+node.arguments[0].getText(input)+')');
    }
    if(host&&called==='createWindowHostExtensions'){
     mark('extensions-owner');imports.add('getNatsumOriginalWindowExtensions');return expression('getNatsumOriginalWindowExtensions(services)');
    }
    if(processHost&&called==='buildHostProcessEnv'){
     imports.add('natsumWindowHostEnvironment');return expression('{...'+node.getText(input)+',...natsumWindowHostEnvironment()}');
    }
    if(renamed[called]){
     mark(called);
     const args=node.arguments.map(value=>ts.visitNode(value,visit));
     if(host&&called==='createLocalServices')args.push(expression('({taskRows:{read:()=>windowHostControllerRuntime.readTaskRows(),subscribe:listener=>windowHostControllerRuntime.subscribeTaskRows(listener)},postToMain:message=>parentPort.postMessage(message)})'));
     return context.factory.updateCallExpression(node,context.factory.createIdentifier(renamed[called]),node.typeArguments,args);
    }
   }
   return ts.visitEachChild(node,visit,context);
  };
  return root=>ts.visitNode(root,visit);
 }]);
 for(const [key,count]of Object.entries(main?{'help-source':1}:about?{'about-name':3,'about-icon':1}:
     appMenu||tray?{'product-label':2}:commands?{'release-url':1,'release-entry':1}:architecture?{'release-url':1,translation:1}:{}))
  if(counts[key]!==count)throw Error('Review native '+key+' in '+name);
 if(fileManager&&(counts['reveal-file']!==1||counts['reveal-finder']!==1))throw Error('Review file manager target in '+name);
 if(updateMenu&&counts['update-menu']!==(name.endsWith('desktopApplicationMenu.ts')?2:1))
  throw Error('Review desktop update menu conditions in '+name);
 if(updater)for(const key of ['initAutoUpdater','checkForUpdateMenuClick','refreshAutoUpdaterReleaseChannel','update-label','update-poll']){
  if(counts[key]!==1)throw Error('Review desktop update owner: '+key);
 }
 for(const key of host?['settings-migration-owner','repository-owner','extensions-owner','sync-state-owner','createLocalServices','createHostDatabaseStartup']:main?['createSettingService','createCredentialService','resolveStartupWindowBootstrap','cloud-startup','startup-owner']:processHost?['renderer-url']:chrome?['renderer-trust']:remoteCdn?['source-release-owner']:early?['early-profile']:playwright?['original-playwright-package']:[]){
  if(!counts[key])throw Error('Original Electron composition seam changed: '+key+' in '+name);
 }
 const output=ts.createPrinter().printFile(transformed.transformed[0]);transformed.dispose();
 const updateOwner=updater?`
import {session as natsumSession,powerMonitor as natsumPower,shell as natsumShell} from 'electron';
const natsumUpdates=createNatsumUpdates({
 app,BrowserWindow,ipcMain,session:natsumSession,powerMonitor:natsumPower,shell:natsumShell,
 channels:PlatformChannels,publish: setAutoUpdaterMenuState,isTrusted:isNatsumRendererUrl,locale:()=>menuLocale
});
`:'';
 return `import {${[...imports].join(',')}} from '${runtime}';\n`+output+updateOwner;
}
