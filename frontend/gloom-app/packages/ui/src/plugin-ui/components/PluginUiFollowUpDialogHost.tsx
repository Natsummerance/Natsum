import { useEffect, useState, useSyncExternalStore } from "react";
import {
  Attachment,
  AttachmentPreview,
  Attachments,
} from "@/components/ai-elements/attachments.js";
import { ImagePreviewDialog } from "@/components/ai-elements/image-preview-dialog.js";
import { Button } from "@/components/ui/button.js";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog.js";
import { Textarea } from "@/components/ui/textarea.js";
import { useGloomIntl } from "@/i18n/IntlProvider.js";
import { formatPluginDisplayName } from "../domain/pluginDisplayName.js";
import {
  buildPluginUiImageFileName,
  type PluginUiImageBlock,
} from "../domain/pluginUiImageBlocks.js";
import {
  getCurrentPluginUiFollowUpRequest,
  resolvePluginUiFollowUpRequest,
  subscribePluginUiFollowUpRequests,
} from "../app/pluginUiFollowUpDialogStore.js";

export const TID_PLUGIN_UI_FOLLOW_UP_DIALOG = "plugin-ui-follow-up-dialog";
export const TID_PLUGIN_UI_FOLLOW_UP_TEXT = "plugin-ui-follow-up-text";
export const TID_PLUGIN_UI_FOLLOW_UP_SEND = "plugin-ui-follow-up-send";

function FollowUpImages({
  pluginId,
  images,
}: {
  pluginId: string;
  images: readonly PluginUiImageBlock[];
}) {
  const { intl } = useGloomIntl();
  const [preview, setPreview] = useState<number | null>(null);
  const items = images.map((image, index) => {
    const filename = buildPluginUiImageFileName(pluginId, index, image.mimeType);
    return {
      alt: filename,
      filename,
      mediaType: image.mimeType,
      src: `data:${image.mimeType};base64,${image.dataBase64}`,
    };
  });
  return (
    <Attachments className="ml-0">
      {items.map(({ filename, mediaType, src }, index) => (
        <Attachment
          key={filename}
          data={{ id: filename, type: "file", filename, mediaType, url: src }}
          className="size-16 overflow-hidden rounded-lg border border-border p-0"
          openLabel={intl.formatMessage({ id: "chat.attachments.preview.open" })}
          onOpen={() => setPreview(index)}
        >
          <AttachmentPreview className="size-full rounded-none" />
        </Attachment>
      ))}
      <ImagePreviewDialog
        items={items}
        initialIndex={preview ?? 0}
        open={preview !== null}
        onOpenChange={(open) => {
          if (!open) setPreview(null);
        }}
      />
    </Attachments>
  );
}

/**
 * 无用户手势时插件代发消息的确认框。prompt 可编辑；挂在 RootShell，与 ConfirmDialogHost 并列。
 */
export function PluginUiFollowUpDialogHost() {
  const { intl } = useGloomIntl();
  const request = useSyncExternalStore(
    subscribePluginUiFollowUpRequests,
    getCurrentPluginUiFollowUpRequest,
    () => null,
  );
  const [draft, setDraft] = useState("");
  useEffect(() => {
    setDraft(request?.prompt ?? "");
  }, [request?.requestId, request?.prompt]);
  if (!request) return null;
  const name = formatPluginDisplayName(request.pluginId);
  const cancel = () => resolvePluginUiFollowUpRequest(request.requestId, null);
  const send = () => resolvePluginUiFollowUpRequest(request.requestId, draft);
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : cancel())}>
      <DialogContent
        className="max-h-[calc(100dvh-2rem)] overflow-y-auto rounded-2xl p-0 sm:max-w-md"
        data-testid={TID_PLUGIN_UI_FOLLOW_UP_DIALOG}
      >
        <div className="flex min-w-0 flex-col gap-3 p-5">
          <DialogHeader className="gap-1 pr-7">
            <DialogTitle>{intl.formatMessage({ id: "pluginUi.followUp.title" })}</DialogTitle>
            <DialogDescription className="text-ui-caption leading-relaxed">
              {intl.formatMessage({ id: "pluginUi.followUp.description" }, { name })}
            </DialogDescription>
          </DialogHeader>
          {request.images?.length ? (
            <FollowUpImages
              key={request.requestId}
              pluginId={request.pluginId}
              images={request.images}
            />
          ) : null}
          <Textarea
            data-testid={TID_PLUGIN_UI_FOLLOW_UP_TEXT}
            value={draft}
            className="max-h-60 min-h-24 rounded-lg border-border bg-background px-3 py-2 text-ui-base leading-relaxed"
            aria-label={intl.formatMessage({ id: "pluginUi.followUp.title" })}
            rows={4}
            onChange={(event) => setDraft(event.target.value)}
          />
          <DialogFooter className="gap-2">
            <Button type="button" variant="ghost" onClick={cancel}>
              {intl.formatMessage({ id: "pluginUi.followUp.cancel" })}
            </Button>
            <Button
              type="button"
              data-testid={TID_PLUGIN_UI_FOLLOW_UP_SEND}
              disabled={!draft.trim()}
              onClick={send}
            >
              {intl.formatMessage({ id: "pluginUi.followUp.send" })}
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  );
}
