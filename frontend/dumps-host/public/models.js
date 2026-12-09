// Feed the original Dumps Models settings page and its footer from the same local catalog as Gloom.
;(() => {
  const endpoints = new Set(['llm/listProviders', 'llm/listConfigurableProviders', 'llm/discoverModels'])
  const ok = value => ({ok: true, value})
  const fail = (message, settingsNs = '') => ({ok: false, error: {
    code: 'llm/model-discovery-rejected', message, details: {settingsNs}
  }})

  function call(endpoint, args, view) {
    const models = view?.models ?? []
    const ids = [...new Set(models.map(model => model.provider))]
    if (endpoint === 'llm/listProviders') return ok(ids.map(id => ({id, name: id})))
    // These routes are supplied by the local model manager, not editable credential namespaces.
    if (endpoint === 'llm/listConfigurableProviders') return ok([])
    const [ns, draft] = args
    if (endpoint !== 'llm/discoverModels' || typeof ns !== 'string' || !ns || !draft || typeof draft !== 'object')
      return fail('模型发现请求无效')
    if (Object.keys(draft).some(key => key !== 'provider'))
      return fail('此模型目录由本机 oMLX 提供，仅支持查询已登记的本机供应商。', ns)
    const provider = draft.provider ?? (ns === 'natsum-local-models' && ids.length === 1 ? ids[0] : ns)
    if (!ids.includes(provider)) return fail('当前本机目录没有该供应商。', ns)
    return ok(models.filter(model => model.provider === provider).map(model => ({
      id: model.id, name: model.name,
      ...(Number.isSafeInteger(model.contextWindow) && model.contextWindow > 0 ? {contextWindow: model.contextWindow} : {}),
      ...(Number.isSafeInteger(model.maxOutputTokens) && model.maxOutputTokens > 0 ? {maxTokens: model.maxOutputTokens} : {}),
    })))
  }

  function subscribe(notify) {
    function receive(event) {
      if (event.origin === location.origin && event.source === parent &&
          event.data?.scope === 'natsum.dumps.v1' && event.data.type === 'view') notify()
    }
    window.addEventListener('message', receive)
    return () => window.removeEventListener('message', receive)
  }

  async function install(ctx, modules, bridge) {
    const [React, {Button}] = await Promise.all([modules.import('react'), modules.import('@dumps/dumps-client-ui-primitives')])
    const h = React.createElement
    function LocalModelFooter() {
      const view = React.useSyncExternalStore(subscribe, bridge.getView)
      const [busy, setBusy] = React.useState(false)
      const [error, setError] = React.useState('')
      async function invoke(action, args) {
        setBusy(true)
        setError('')
        try {
          const answer = await bridge.request(action, args)
          if (!answer.ok) setError(answer.error.message)
        } catch (reason) {
          setError(String(reason?.message || reason))
        } finally { setBusy(false) }
      }
      const rows = view.models.map(model => {
        const selected = view.selection?.id === model.id && view.selection.provider === model.provider
        const running = view.turns?.at(-1)?.state === 'running'
        const engine = model.engine?.toLowerCase() === 'splash' ? 'Splash' : model.engine
        const detail = [engine && engine !== model.provider && engine,
          model.loading ? '加载中' : model.loaded ? '已驻留' : '未驻留',
          model.contextWindow && Number(model.contextWindow).toLocaleString() + ' 上下文'].filter(Boolean).join(' · ')
        return h('li', {key: JSON.stringify([model.provider, model.id]), style: {
          display:'flex', alignItems:'center', gap:12, padding:'6px 0', justifyContent:'space-between'
        }}, h('span', {title: model.id}, model.name, h('small', {style: {display:'block', opacity:.7}}, detail)),
        h(Button, {variant:'ghost', disabled: busy || selected || !model.loaded || running, 'aria-pressed': selected,
          onClick: () => invoke('session/selectModel', [{sessionId:view.sessionId,provider:model.provider,model:model.id}])},
        selected ? '已选择' : '选择'))
      })
      return h('section', {'data-testid':'natsum-dumps-local-models', 'aria-label':'本机模型'},
        h('div', {style:{display:'flex', alignItems:'center', justifyContent:'space-between', gap:12}},
          h('strong', null, '本机模型'),
          h(Button, {variant:'outline', disabled:busy, onClick:() => invoke('models/openLocalSettings', [])}, '本机模型设置')),
        rows.length ? h('ul', {style:{margin:0, padding:0, listStyle:'none'}}, rows)
          : h('p', null, '本机模型目录暂无数据。可在本机模型设置中刷新。'),
        error && h('p', {role:'alert'}, error))
    }
    ctx.slots.inject('settings.models.footer', () => ctx.slots.register(
      {name:'settings.models.footer', id:'natsum-local-models', order:0}, LocalModelFooter))
  }

  window.NatsumModels = {endpoints, call, install}
})()
