/** Natsum adapter for the exact Dump TextBody inputs; runtime and data stay with the host. */
export interface TextPage { readonly text: string; readonly lines: number }
export interface DocumentTextPage extends TextPage { readonly offset: number }
export interface DocumentPreviewProps {
  content: { readonly kind: 'text'; readonly text: string; readonly pages: readonly DocumentTextPage[]; readonly eof: boolean }
  useTabInfo(): { tab: { navigation: { params?: { line?: number } } } }
}
