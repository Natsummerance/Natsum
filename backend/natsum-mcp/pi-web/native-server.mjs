// Per-run owned endpoint; reuses the existing Bing/fetch MCP implementation.
import {createPiWebService} from './server.mjs';
const server=createPiWebService();
server.listen(0,'127.0.0.1',()=>process.stdout.write(JSON.stringify({url:`http://127.0.0.1:${server.address().port}/mcp`})+'\n'));
for(const signal of ['SIGTERM','SIGINT'])process.once(signal,()=>server.close(()=>process.exit(0)));
