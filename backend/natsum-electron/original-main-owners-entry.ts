// Keep original Main owners. The Natsum bootstrap supplies real ports later;
// this entry deliberately does not import main/index.ts or start its cloud graph.
export {createExtensionHostSupervisor} from '../../frontend/gloom-app/packages/desktop/src/main/extensionHostSupervisor.js';
export {installPluginSandboxHost,getPluginSandboxHost} from '../../frontend/gloom-app/packages/desktop/src/main/pluginSandbox/host.js';
export {installPluginSandboxProtocol,PLUGIN_SANDBOX_PRIVILEGED_SCHEME} from '../../frontend/gloom-app/packages/desktop/src/main/pluginSandbox/protocol.js';
export {registerPlatformIpcHandlers} from '../../frontend/gloom-app/packages/desktop/src/main/desktopMainIpcPlatform.js';
export {registerRemoteIpcHandlers} from '../../frontend/gloom-app/packages/desktop/src/main/desktopMainIpcRemote.js';
