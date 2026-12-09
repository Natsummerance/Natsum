import { useGloomIntl } from "@/i18n/IntlProvider.js";
import { TextBody } from "./original/text/TextBody.js";
import type { DocumentTextPage } from "./original/document/contract.js";
import "./preview.css";

/** 状态及文件页面由宿主真实服务提供；本组件不读取文件或生成占位数据。 */
export type NatsumDumpsTextPreviewState =
  | { status: "disconnected" }
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error"; message: string }
  | {
      status: "ready";
      path: string;
      text: string;
      pages: readonly DocumentTextPage[];
      eof: boolean;
      line?: number;
    };

export function NatsumDumpsTextPreview({
  state = { status: "disconnected" },
}: {
  state?: NatsumDumpsTextPreviewState;
}) {
  const { intl } = useGloomIntl();
  if (state.status !== "ready") {
    const id = state.status === "disconnected" ? "natsum.dumps.previewDisconnected"
      : state.status === "idle" ? "natsum.dumps.previewIdle"
        : state.status === "loading" ? "natsum.dumps.previewLoading"
          : "natsum.dumps.previewError";
    return <p role="status">{intl.formatMessage({ id })}{state.status === "error" ? `: ${state.message}` : null}</p>;
  }
  return (
    <section className="natsum-dumps-text-preview" aria-label={state.path}>
      <TextBody
        content={{ kind: "text", text: state.text, pages: state.pages, eof: state.eof }}
        useTabInfo={() => ({ tab: { navigation: { params: { line: state.line } } } })}
      />
    </section>
  );
}
