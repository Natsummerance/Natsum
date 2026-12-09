// This endpoint is provisioned by the parent for the lifetime of a single kernel turn.
export function kernelUrl(value = process.env.NATSUM_KERNEL_MCP_URL) {
  if (!value) return
  const url = new URL(value)
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port ||
      url.username || url.password || url.search || url.hash || url.pathname.length < 2)
    throw new Error('Invalid local kernel MCP endpoint')
  return url
}
