import {lookup} from 'node:dns'
import {createRequire} from 'node:module'

// Reuse Natsum's installed dependencies. Revalidate at connection time, including redirects.
const require = createRequire(new URL('../../../frontend/gloom-app/package.json', import.meta.url))
const client = require('undici')
const ipaddr = require('ipaddr.js')

export function publicAddress(value) {
  if (!ipaddr.isValid(value)) return false
  const address = ipaddr.process(value)
  if (address.range() !== 'unicast') return false
  return address.kind() === 'ipv4' || address.match(ipaddr.parse('2000::'), 3)
}

function publicLookup(host,opts,callback) {
  lookup(host,{...opts,all:true},(error,addresses)=>{
    if(error) return callback(error)
    if(!addresses.length || !addresses.every(item=>publicAddress(item.address))) {
      return callback(Error('此工具只读取公网地址。'))
    }
    if(opts.all) return callback(null,addresses)
    return callback(null,addresses[0].address,addresses[0].family)
  })
}

export const publicDispatcher = new client.Agent({connect:{lookup:publicLookup}})

// Pi supplies its own global fetch. Its bundled transport may use a different
// dispatcher ABI, losing response headers and leaving compressed bytes encoded.
// Keep the HTTP client, parser and validated DNS agent on one dependency.
export function fetchPublic(url, options) {
  return client.fetch(url, {...options, dispatcher:publicDispatcher, redirect:'manual'})
}
