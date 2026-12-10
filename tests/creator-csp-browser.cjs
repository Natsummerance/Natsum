// Original Creator evaluator under the real source server's HTTP CSP. No model.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const esbuild=require('../frontend/gloom-app/node_modules/esbuild');
const {spawn}=require('node:child_process'),readline=require('node:readline');
const fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const fixture=String.raw`
import json,sys,socket,threading
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'backend/natsum-service'))
from service import Server,Workspace,Handler
class ProbeHandler(Handler):
 def send_header(self,name,value):
  if name=='Content-Security-Policy' and self.path.endswith('/blocked.html'):value=value.replace(" 'unsafe-eval'",'')
  return super().send_header(name,value)
sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
workspace=Workspace(sys.argv[1]);frontend=Workspace(sys.argv[2])
server=Server(port,workspace,'http://127.0.0.1:'+str(port),frontend=frontend,title_provider=lambda _:None);server.RequestHandlerClass=ProbeHandler
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();print(json.dumps({'origin':server.origin}),flush=True)
try:sys.stdin.read()
finally:
 server.shutdown();server.server_close();thread.join()
 if server.terminals:server.terminals.close()
 workspace.close();frontend.close()
`;
async function main(){
 const temp=await fs.mkdtemp(path.join(os.tmpdir(),'natsum-creator-csp-')),frontend=path.join(temp,'frontend'),workspace=path.join(temp,'workspace');
 await fs.mkdir(path.join(frontend,'assets/dumps'),{recursive:true});await fs.mkdir(workspace);
 const html='<!doctype html><div id="root"></div><script src="/assets/creator-fixture.js"></script>';
 for(const file of ['natsum.html','assets/dumps/probe.html','assets/dumps/blocked.html'])await fs.writeFile(path.join(frontend,file),html);
 const source=`import{evaluateClientHalf,DynamicCordisStyles}from './runtime/deps/dsh/node_modules/@deepseek-ai/dsh-cordis-client-runner/src/client/evaluator.ts';
import{createRoot}from'react-dom/client';import{flushSync}from'react-dom';
(async()=>{const styles=new DynamicCordisStyles('synthetic-creator'),calls=[];
try{const plugin=await evaluateClientHalf('synthetic-creator',${JSON.stringify("return {name:'synthetic',apply(ctx){styles.insert('strong{color:rgb(10,20,30)}');return host.call('fixture.echo',{value:'Creator works'}).then(answer=>ctx.mount(React.createElement('strong',{'data-testid':'creator-proof'},answer)))}}")},{invoke:async(method,args)=>{calls.push({method,args});return args.value;},noteError:message=>{throw Error(message);}},styles);
const view=createRoot(document.getElementById('root'));await plugin.apply({mount:element=>flushSync(()=>view.render(element))});
const result={text:document.querySelector('[data-testid=creator-proof]').textContent,calls,styleCount:styles.count};styles.dispose();result.stylesAfterDispose=styles.count;window.creatorFixture=result;document.body.dataset.state='ready';}
catch(error){window.creatorFixture={name:error.name,message:error.message};document.body.dataset.state='error';}})();`;
 esbuild.buildSync({stdin:{contents:source,resolveDir:root,loader:'ts'},alias:{react:path.dirname(require.resolve('../frontend/gloom-app/node_modules/react/package.json')),'react-dom':path.dirname(require.resolve('../frontend/gloom-app/node_modules/react-dom/package.json'))},bundle:true,platform:'browser',format:'iife',outfile:path.join(frontend,'assets/creator-fixture.js'),logLevel:'silent'});
 const host=spawn('python3',['-u','-c',fixture,workspace,frontend],{cwd:root,stdio:['pipe','pipe','pipe']});let stderr='',browser;
 host.stderr.on('data',chunk=>stderr+=chunk);const report={checks:[],models:0,external:0};
 try{
  const info=await new Promise((resolve,reject)=>{readline.createInterface({input:host.stdout}).once('line',line=>{try{resolve(JSON.parse(line));}catch(error){reject(error);}});host.once('exit',code=>reject(Error('fixture exited '+code+': '+stderr)));});
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});const page=await browser.newPage();
  for(const route of ['/','/assets/dumps/probe.html']){
   const response=await page.goto(info.origin+route);await page.waitForFunction(()=>document.body.dataset.state==='ready'||document.body.dataset.state==='error');
   const result=await page.evaluate(()=>window.creatorFixture);assert.equal(await page.locator('body').getAttribute('data-state'),'ready',JSON.stringify(result));
   assert.deepEqual(result,{text:'Creator works',calls:[{method:'fixture.echo',args:{value:'Creator works'}}],styleCount:1,stylesAfterDispose:0});
   assert.match(response.headers()['content-security-policy'],/'unsafe-eval'/);report.checks.push('original evaluator renders and calls its host under real HTTP '+route+' CSP, with original style cleanup');
  }
  const blocked=await page.goto(info.origin+'/assets/dumps/blocked.html');await page.waitForFunction(()=>document.body.dataset.state==='error');const rejection=await page.evaluate(()=>window.creatorFixture);
  assert.equal(rejection.name,'EvalError');assert(!blocked.headers()['content-security-policy'].includes("'unsafe-eval'"));report.checks.push('negative control removing only unsafe-eval really blocks the original evaluator');
  await fs.writeFile(path.join(root,'reports/creator-csp-browser.json'),JSON.stringify(report,null,2)+'\n');console.log(JSON.stringify({passed:report.checks.length,models:0,external:0}));
 }finally{await browser?.close();const exit=new Promise(resolve=>host.once('exit',resolve));host.stdin.end();await exit;await fs.rm(temp,{recursive:true,force:true});}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
