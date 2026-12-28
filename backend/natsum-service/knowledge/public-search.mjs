// The complete offline app includes the same DSH search engines as Pi.
import {searchWeb} from '../../natsum-mcp/pi-web/local-web-core.mjs';
const chunks=[];
for await (const chunk of process.stdin) chunks.push(chunk);
const args=JSON.parse(Buffer.concat(chunks).toString('utf8'));
const value=await searchWeb(args,AbortSignal.timeout(18000));
process.stdout.write(JSON.stringify(value),()=>process.exit(0));
