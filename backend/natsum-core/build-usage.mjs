import {createRequire} from "node:module";
import {fileURLToPath} from "node:url";
const require=createRequire(new URL("../../frontend/gloom-app/package.json",import.meta.url));
await require("esbuild").build({entryPoints:[fileURLToPath(new URL("./usage-entry.ts",import.meta.url))],outfile:fileURLToPath(new URL("./src/upstream-usage.mjs",import.meta.url)),bundle:true,platform:"node",format:"esm",target:"node24"});

