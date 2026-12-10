import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,rm} from 'node:fs/promises'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {ConversationHistory} from '../src/history.mjs'
const turn=id=>({id,text:'合成第一条用户输入',answer:'synthetic response',reasoning:'',model:'fixture',started:1,ended:2,state:'completedSuccess'})
test('9B generated title commits once and custom rename wins in either order',async t=>{
 const root=await mkdtemp(join(tmpdir(),'natsum-title-history-'));t.after(()=>rm(root,{recursive:true,force:true}))
 const history=new ConversationHistory(join(root,'history.sqlite'));t.after(()=>history.close())
 const scope={workspace:'/synthetic',sessionId:'one'}
 history.append({...scope,turn:turn('first'),expectedTurnCount:0})
 assert.equal(history.title({...scope,title:'错误首轮',source:'generated',firstTurnId:'wrong'}).updated,false)
 assert.equal(history.title({...scope,title:'辅助模型标题',source:'generated',firstTurnId:'first'}).updated,true)
 assert.equal(history.title({...scope,title:'第二次生成',source:'generated',firstTurnId:'first'}).updated,false)
 assert.equal(history.title({...scope,title:'用户自定标题',source:'custom'}).updated,true)
 assert.equal(history.title({...scope,title:'迟到生成',source:'generated',firstTurnId:'first'}).updated,false)
 assert.equal(history.list({workspace:scope.workspace}).sessions[0].title,'用户自定标题')
 const other={workspace:'/synthetic',sessionId:'two'}
 history.title({...other,title:'生成前用户改名',source:'custom'})
 history.append({...other,turn:turn('second'),expectedTurnCount:0})
 assert.equal(history.title({...other,title:'不得覆盖',source:'generated',firstTurnId:'second'}).updated,false)
 assert.equal(history.list({workspace:scope.workspace}).sessions.find(s=>s.id==='two').title,'生成前用户改名')
 assert.equal(history.title({...scope,workspace:'/other',title:'跨工作区',source:'generated',firstTurnId:'first'}).updated,false)
 const before=history.list({workspace:scope.workspace}).sessions.find(s=>s.id==='one')
 history.purge({...scope,expectedTurnCount:before.turnCount,expectedUpdatedAt:before.updatedAt})
 assert.throws(()=>history.title({...scope,title:'不能复活',source:'custom'}),/deleted/)
})
