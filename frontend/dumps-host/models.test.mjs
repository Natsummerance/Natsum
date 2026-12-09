import { strict as assert } from 'node:assert'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

const window = {}
runInNewContext(await readFile(new URL('./public/models.js', import.meta.url), 'utf8'), {window})
const models = window.NatsumModels
const view = {
  sessionId: 'fixture-session', turns: [], selection: {provider:'oMLX', id:'b'},
  models: [
    {provider:'oMLX', id:'a', name:'First', loaded:true, engine:'splash', contextWindow:4096, maxOutputTokens:1800},
    {provider:'oMLX', id:'b', name:'Second', loaded:false, engine:'oMLX'},
  ],
}
const plain = object => JSON.parse(JSON.stringify(object))

test('Dumps discovery and providers use the live local directory', () => {
  assert.deepEqual(plain(models.call('llm/listProviders', [], view)), {ok:true, value:[{id:'oMLX', name:'oMLX'}]})
  assert.deepEqual(plain(models.call('llm/listConfigurableProviders', [], view)), {ok:true,value:[]})
  assert.deepEqual(plain(models.call('llm/discoverModels', ['natsum-local-models', {provider:'oMLX'}], view)).value,
    [{id:'a',name:'First',contextWindow:4096,maxTokens:1800}, {id:'b',name:'Second'}])
  assert.deepEqual(plain(models.call('llm/listProviders', [], {})).value, [])
  const request = {provider:'oMLX', baseURL:'https://unreachable.invalid', apiKey:'synthetic-test-only'}
  const refused = models.call('llm/discoverModels', ['test',request], view)
  assert.equal(refused.ok,false)
  assert.doesNotMatch(JSON.stringify(refused), /unreachable|synthetic-test-only/)
  assert.equal(models.call('llm/discoverModels', ['test',{provider:'unknown'}], view).ok, false)
})

test('native fallback uses the registered footer, original button and host selection', async () => {
  const granted = [], rendered = [], requests = [], Button = Symbol('original Dumps button')
  let footer
  const slots = {
    inject(name, apply) { assert.equal(name, 'settings.models.footer'); apply() },
    register(contract, component) { assert.equal(contract.name, 'settings.models.footer'); footer = component },
  }
  const React = {
    createElement(type, props, ...children) { const node = {type,props,children}; rendered.push(node); return node },
    useSyncExternalStore(subscribe,get) { return get() },
    useState(value) { return [value, () => {}] },
  }
  await models.install({slots}, {async import(name) {granted.push(name); return name==='react' ? React : {Button}}},
    {getView:()=>view, request:async (...args)=>{ requests.push(args); return {ok:true} }})
  assert.deepEqual(granted, ['react','@dumps/dumps-client-ui-primitives'])
  footer()
  const buttons=rendered.filter(node=>node.type===Button)
  assert.deepEqual(buttons.map(node=>node.props.disabled),[false,true,false])
  assert.ok(rendered.some(node=>node.children.some(child=>typeof child==='string' && child.includes('Splash'))))
  await buttons[0].props.onClick()
  await buttons[2].props.onClick()
  assert.deepEqual(plain(requests), [
    ['session/selectModel', [{sessionId:'fixture-session',provider:'oMLX',model:'a'}]], ['models/openLocalSettings', []],
  ])
})
