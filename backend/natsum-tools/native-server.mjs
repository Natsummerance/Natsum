// 每会话持有的内置工具端点：浏览器控制（playwright-mcp）与 Computer Use（macOS）。
// 启动后向 stdout 打印两个 127.0.0.1 端点，由 native.py 注入内核 MCP 配置。
import {createBrowserService} from './browser-server.mjs'
import {createComputerService} from './computer-server.mjs'

const browser=await createBrowserService()
const computer=createComputerService()
browser.listen(0,'127.0.0.1')
computer.listen(0,'127.0.0.1')
await Promise.all([
 new Promise(resolve=>browser.once('listening',resolve)),
 new Promise(resolve=>computer.once('listening',resolve)),
])
process.stdout.write(JSON.stringify({
 browser:`http://127.0.0.1:${browser.address().port}/mcp`,
 computer:`http://127.0.0.1:${computer.address().port}/mcp`,
})+'\n')
for(const signal of ['SIGTERM','SIGINT'])process.once(signal,()=>{
 browser.close(()=>{});computer.close(()=>{});setTimeout(()=>process.exit(0),3000);
})