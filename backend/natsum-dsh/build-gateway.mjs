import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./gateway-upstream-entry.ts',import.meta.url))],bundle:true,format:'esm',platform:'node',target:'node24',outfile:fileURLToPath(new URL('./upstream-connection-rpc.mjs',import.meta.url))});
await import('./full-host-plugins/build.mjs');
