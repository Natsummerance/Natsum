import { retrieve as localRetrieve } from './retrieval-client.mjs';
// dsh 内核原生免钥搜索 provider：复用 pi-web 内已评审的 DSH 搜索引擎
// （DuckDuckGo/Bing/So 多引擎，见 backend/natsum-mcp/pi-web/dsh/），注册进
// ctx.web 后由 dsh-tool-web 的 web_search 直接使用，不再依赖 natsum_web MCP 服务。
import {search} from '../natsum-mcp/pi-web/dsh/engines.js'

/** Cordis 插件名（loader 诊断用）。 */
const name = 'natsum-web-search'
/** 注入的 web 能力缝。 */
const inject = ['web']

/** 把 DSH 引擎结果映射为 ctx.web 的规范化搜索结果。 */
function toWebResult(result, maxResults) {
  const sources = (result.sources ?? []).slice(0, maxResults).map((source) => ({
    url: source.url,
    ...(source.title ? { title: source.title } : {}),
    ...(source.snippet ? { snippet: source.snippet } : {}),
    ...(source.publishedAt ? { publishedAt: source.publishedAt } : {}),
  }))
  return { sources, truncated: (result.sources ?? []).length > sources.length }
}

function apply(ctx, config) {
  const limits = config ?? {}
  const provider = {
    id: 'natsum-keyless',
    title: 'Natsum 内置搜索',
    description: {
      en: 'Natsum built-in keyless web search (DuckDuckGo/Bing multi-engine).',
      zh: 'Natsum 内置免钥联网搜索（DuckDuckGo/Bing 多引擎）。',
    },
    available: () => true,
    ready: async () => true,
    search: async (request, signal) => {
      const limit = Math.max(1, Math.min(10, request.maxResults ?? limits.maxResults ?? 8))
      const result = (await localRetrieve(String(request.query ?? ''),limit,signal,limits)) ?? await search(String(request.query ?? ''), signal, {
        limit,
        timeoutMs: 12000,
        softMs: 4500,
        wait: 'auto',
        useProxy: false,
        hostIds: limits.hostIds ?? ['ddg-html', 'ddg-lite', 'www.bing', 'cn.bing', 'so'],
        anysearchApiKey: '',
        firecrawlApiKey: '',
        timeRange: 'off',
      })
      const mapped = toWebResult(result, limit)
      if (!mapped.sources.length) {
        const failures = (result.failures ?? []).map((failure) =>
          typeof failure === 'string' ? failure : `${failure.engine ?? failure.id ?? 'engine'}: ${failure.reason ?? '未知错误'}`)
        throw new Error('搜索服务未能完成查询' + (failures.length ? '：' + failures.join('; ') : ''))
      }
      return mapped
    },
  }
  ctx.web.registerSearchProvider(provider)
  if (process.env.NATSUM_NATIVE_DEBUG !== '1') return
  try { process.stderr.write('[natsum-web-search] search provider registered: natsum-keyless\n') } catch {}
  // 诊断：注册后与稍后各打印一次完整路由状态——provider 目录、各路由实际选中的
  // provider、就绪状态与环境变量。定位「provider 已注册但 web_search 不出现」类问题。
  const report = async (when) => {
    const parts = []
    try {
      const list = typeof ctx.web.listProviders === 'function' ? await ctx.web.listProviders() : {}
      parts.push('search-ids=' + JSON.stringify((list.search ?? []).map((p) => p.id)))
      parts.push('fetch-ids=' + JSON.stringify((list.fetch ?? []).map((p) => p.id)))
      parts.push('own.available=' + String(provider.available()))
      parts.push('own.ready=' + String(await provider.ready('natsum')))
      for (const route of ['natsum', undefined]) {
        try {
          const selected = typeof ctx.web.selectSearchProvider === 'function' ? ctx.web.selectSearchProvider(route) : undefined
          parts.push(`select(${route})=${selected?.id ?? String(selected)}`)
        } catch (error) {
          parts.push(`select(${route})=ERR:${error?.code ?? error?.message ?? error}`)
        }
      }
      parts.push('ready(natsum)=' + String(typeof ctx.web.searchReady === 'function' ? await ctx.web.searchReady('natsum') : 'n/a'))
      parts.push('ready(undefined)=' + String(typeof ctx.web.searchReady === 'function' ? await ctx.web.searchReady(undefined) : 'n/a'))
      parts.push('env.DSH_WEB_SEARCH_PROVIDER=' + JSON.stringify(process.env.DSH_WEB_SEARCH_PROVIDER ?? null))
      process.stderr.write(`[natsum-web-search] ${when} ${parts.join(' ')}\n`)
    } catch (error) {
      try { process.stderr.write(`[natsum-web-search] ${when} report failed: ${error?.message ?? error}\n`) } catch {}
    }
  }
  setTimeout(() => void report('t+0s'), 0)
  setTimeout(() => void report('t+5s'), 5000)
  setTimeout(() => void report('t+20s'), 20000)
}

export { apply, inject, name }
