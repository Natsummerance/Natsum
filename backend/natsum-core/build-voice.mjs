// Only bundle the original voice-input lifecycle. No service or model is started.
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./voice-input-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-voice.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',
 banner:{js:'import{createRequire as natsumVoiceRequire}from"node:module";const require=natsumVoiceRequire(import.meta.url);'}});
