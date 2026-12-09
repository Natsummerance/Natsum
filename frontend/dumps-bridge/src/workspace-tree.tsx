import { useEffect, useRef, useState } from 'react'
import { DumpsFileTree, type TreeDirectoryState, type TreeEntry } from './file-tree.tsx'

/** The two fields consumed from Gloom's real FileEntry, plus its server path. */
export interface WorkspaceEntry {
  name: string
  path: string
  type: 'file' | 'directory'
}

/** Compatible with the read-only part of Gloom IFileService. */
export interface WorkspaceFileService {
  readdir(params: { path: string; includeHidden?: boolean }): Promise<WorkspaceEntry[]>
}

export interface DumpsWorkspaceTreeProps {
  root?: string
  service?: WorkspaceFileService
  onOpen?: (entry: WorkspaceEntry) => void
}

interface State {
  root: string
  service: WorkspaceFileService
  levels: Record<string, WorkspaceEntry[]>
  directories: Record<string, TreeDirectoryState>
  expanded: string[]
  rootError?: string
  ready: boolean
}

/** A real Gloom directory reader owns data; the original Dumps factory owns drawing. */
export function DumpsWorkspaceTree({ root, service, onOpen }: DumpsWorkspaceTreeProps) {
  const [state, setState] = useState<State>()
  const generation = useRef(0)
  useEffect(() => {
    const token = ++generation.current
    if (!root || !service) { setState(undefined); return }
    setState({ root, service, levels: {}, directories: {}, expanded: [], ready: false })
    void Promise.resolve().then(() => service.readdir({ path: root })).then(entries => {
      if (token !== generation.current) return
      setState(current => current?.service === service && current.root === root
        ? { ...current, levels: { [root]: entries }, ready: true } : current)
    }, reason => {
      if (token !== generation.current) return
      setState(current => current?.service === service && current.root === root
        ? { ...current, rootError: reason instanceof Error ? reason.message : String(reason) } : current)
    })
    return () => { generation.current++ }
  }, [root, service])

  if (!root || !service) return <div role="status">文件服务未连接。</div>
  if (!state || state.root !== root || state.service !== service) return <div role="status">正在读取工作区…</div>
  if (state.rootError !== undefined) return <div role="alert">无法读取工作区：{state.rootError}</div>
  if (!state.ready) return <div role="status">正在读取工作区…</div>

  const entries: TreeEntry[] = Object.values(state.levels).flat().map(entry => ({
    path: entry.path, name: entry.name, meta: { kind: entry.type },
  }))
  const rootKey = root === '/' ? '' : root.replace(/\/$/, '')
  const directories = root === '/' ? { ...state.directories, '': state.directories['/'] } : state.directories
  const toggle = (entry: TreeEntry, expand: boolean) => {
    const path = entry.path
    setState(current => {
      if (!current || current.root !== root || current.service !== service) return current
      const expanded = expand ? [...new Set([...current.expanded, path])] : current.expanded.filter(item => item !== path)
      return { ...current, expanded }
    })
    if (!expand || state.levels[path] || state.directories[path]?.loading) return
    const token = generation.current
    setState(current => current && ({ ...current, directories: { ...current.directories, [path]: { loading: true } } }))
    void Promise.resolve().then(() => service.readdir({ path })).then(list => {
      if (token !== generation.current) return
      setState(current => current?.root === root && current.service === service
        ? { ...current, levels: { ...current.levels, [path]: list }, directories: { ...current.directories, [path]: {} } } : current)
    }, reason => {
      if (token !== generation.current) return
      setState(current => current?.root === root && current.service === service
        ? { ...current, directories: { ...current.directories, [path]: { failure: reason instanceof Error ? reason.message : String(reason) } } } : current)
    })
  }
  return <DumpsFileTree root={rootKey} entries={entries} expanded={state.expanded} directories={directories}
    canOpen={() => onOpen !== undefined} onToggle={toggle} onOpen={entry => {
      const item = Object.values(state.levels).flat().find(candidate => candidate.path === entry.path)
      if (item) onOpen?.(item)
    }} />
}
