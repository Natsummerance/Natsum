"""Per-tool research budgets on the private host and public reader MCPs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import json
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from kernel_mcp import NativeMcp
from knowledge.tools import TOOLS


class ResearchDeadlines(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.active=SimpleNamespace(executor='zcode',native_owner=SimpleNamespace(data_root=Path(tmp.name)),
                                    runtime_context={'sessionId':'deadline','permission':'workspace-write'},
                                    cancelled=Event())
        self.peer=NativeMcp(None,self.active)

    def catalog(self):
        result=self.peer.rpc(dict(jsonrpc='2.0',id=1,method='tools/list'))['result']
        return {t['name']:t for t in result['tools']}

    def test_deadlines_cannot_change_permissions_or_other_kernels(self):
        external={'name':'mcp__external__web_research','_meta':{'timeoutMs':7_500}}
        self.peer.bridge=SimpleNamespace(native_tools=lambda:[external])
        tools=self.catalog()
        self.assertEqual(tools[external['name']]['_meta'],{'timeoutMs':7_500})
        self.assertEqual({name for name,t in tools.items() if t.get('_meta',{}).get('timeoutMs')==180_000},
                         {'web_research','knowledge_collect'})
        for name in ('web_research','knowledge_collect'):
            self.assertEqual(tools[name]['_meta']['timeoutMs'],180_000)
            self.assertNotIn('_meta',TOOLS[name])
            self.assertEqual(tools[name]['inputSchema'],TOOLS[name]['inputSchema'])
        self.active.runtime_context['planMode']=True
        self.assertNotIn('knowledge_collect',self.catalog())
        self.active.executor='loop'
        self.assertNotIn('_meta',self.catalog()['web_research'])
        self.active.cancelled.set()
        with self.assertRaisesRegex(ValueError,'cancelled'):
            self.peer.rpc(dict(jsonrpc='2.0',id=2,method='tools/call',params={'name':'web_research'}))

    def test_gloom_reads_the_budget_without_polluting_model_arguments(self):
        # Exercise a real tools/list round-trip, never call a search provider.
        script="""
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {once} from 'node:events'
import {createPiWebService} from './pi-web/server.mjs'
import {normalizeMcpToolDescriptor} from './gloom/descriptor.ts'
import {sdk} from './sdk.mjs'
import {mcpServers} from '../native-runtime.mjs'
process.env.NATSUM_KERNEL_MCP_URL='http://127.0.0.1:1/kernel/fixture'
process.env.NATSUM_WEB_MCP_URL='http://127.0.0.1:2/mcp'
for(const [name,config] of Object.entries(mcpServers())){
  assert.deepEqual(mcpServers('claude')[name],{...config,timeout:180_000})
  assert(!('timeout' in config))
}
const {Client}=sdk('client/index')
const {StreamableHTTPClientTransport}=sdk('client/streamableHttp')
const host=JSON.parse(readFileSync(0,'utf8'))
for(const kernel of ['zcode','opencode']){
  process.env.NATSUM_WEB_MCP_CLIENT=kernel
  const server=createPiWebService().listen(0,'127.0.0.1')
  await once(server,'listening')
  const client=new Client({name:'fixture',version:'1'})
  try{
    await client.connect(new StreamableHTTPClientTransport(new URL('http://127.0.0.1:'+server.address().port+'/mcp')))
    const {tools}=await client.listTools()
    assert.deepEqual(tools.map(t=>t.name).sort(),['web_fetch','web_search'])
    for(const tool of [...tools,...host]){
      const web=tools.includes(tool)
      const info=normalizeMcpToolDescriptor(web?'natsum_web':'natsum_host',tool,30_000)
      const heavy=web?kernel==='zcode':['web_research','knowledge_collect'].includes(tool.name)
      assert.equal(info.timeoutMs,heavy?180_000:30_000)
      assert.equal(JSON.stringify(info.inputSchema).includes('timeoutMs'),false)
    }
  }finally{await client.close();server.closeAllConnections();server.close()}
}
"""
        subprocess.run(['node','--input-type=module','-e',script],input=json.dumps(list(self.catalog().values())),
                       cwd=ROOT/'backend/natsum-mcp',text=True,timeout=15,check=True)


if __name__=='__main__':
    unittest.main()
