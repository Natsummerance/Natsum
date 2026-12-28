import type { IMediaPreviewService } from "@gloom/services";
import { useCallback, useEffect, useRef, useState, type SyntheticEvent } from "react";
import { useGloomIntl } from "@/i18n/IntlProvider.js";
import { isPreviewPaneMissingFileError, type MediaCodeViewerSource } from "@/lib/codeViewer.js";
import { decodeBase64ToArrayBuffer } from "@/lib/officeFilePreview.js";
import { logger } from "@/logger.js";

export function resolveMediaPlaybackErrorMessageId(
  code: number | undefined,
): "codeViewer.mediaUnsupported" | "codeViewer.mediaLoadFailed" {
  return code === 3 || code === 4 ? "codeViewer.mediaUnsupported" : "codeViewer.mediaLoadFailed";
}

// 时间线与侧栏共享原生播放器、租约续期和播放位置恢复。只在渲染媒体时申请租约。
export function PreviewPaneMediaContent({
  source: mediaSource,
  mediaPreviewService,
  inline = false,
}: {
  source: MediaCodeViewerSource;
  mediaPreviewService: IMediaPreviewService | null;
  inline?: boolean;
}) {
  const { intl } = useGloomIntl();
  const { path, kind } = mediaSource;
  const [error, setError] = useState<string | null>(null);
  const mediaLabels = {
    loading: intl.formatMessage({ id: "codeViewer.loadingMedia" }),
    unavailable: intl.formatMessage({ id: "codeViewer.mediaUnavailable" }),
    unsupported: intl.formatMessage({ id: "codeViewer.mediaUnsupported" }),
  };
  const [loadingMediaPreview, setLoadingMediaPreview] = useState(false);
  const [mediaPreviewUrl, setMediaPreviewUrl] = useState<string | null>(null);
  const [mediaPreviewId, setMediaPreviewId] = useState<string | null>(null);
  const mediaPreviewGenerationRef = useRef(0);
  const reprepareRef = useRef<(() => void) | null>(null);
  const mediaRefreshAttemptedRef = useRef(false);
  const mediaRefreshInFlightRef = useRef(false);
  const mediaRefreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mediaPlaybackRestoreRef = useRef<{
    currentTime: number;
    paused: boolean;
    volume: number;
    muted: boolean;
  } | null>(null);

  useEffect(() => {
    let disposed = false;
    let objectUrl: string | null = null;
    let preparedPreviewId: string | null = null;
    const generation = ++mediaPreviewGenerationRef.current;

    setLoadingMediaPreview(true);
    setMediaPreviewUrl(null);
    setMediaPreviewId(null);
    setError(null);
    mediaRefreshAttemptedRef.current = false;
    mediaRefreshInFlightRef.current = false;
    if (mediaRefreshTimerRef.current) clearTimeout(mediaRefreshTimerRef.current);
    mediaRefreshTimerRef.current = null;
    mediaPlaybackRestoreRef.current = null;
    if (!mediaPreviewService) {
      setLoadingMediaPreview(false);
      setError(intl.formatMessage({ id: "codeViewer.mediaUnavailable" }));
      return () => {
        disposed = true;
      };
    }

    const prepare = () =>
      void mediaPreviewService
        .prepare({
          path,
          expectedKind: kind,
        })
        .then((preview) => {
          const previewId = "previewId" in preview ? preview.previewId : null;
          if (previewId) preparedPreviewId = previewId;
          if (disposed || generation !== mediaPreviewGenerationRef.current) {
            if (previewId && mediaPreviewService?.release) {
              void mediaPreviewService.release({ previewId }).catch(() => undefined);
            }
            return;
          }
          if ("url" in preview) {
            if (previewId) setMediaPreviewId(previewId);
            setMediaPreviewUrl(preview.url);
          } else {
            objectUrl = URL.createObjectURL(
              new Blob([decodeBase64ToArrayBuffer(preview.dataBase64)], {
                type: preview.mediaType,
              }),
            );
            setMediaPreviewUrl(objectUrl);
          }
        })
        .catch((previewError: unknown) => {
          if (disposed || generation !== mediaPreviewGenerationRef.current) return;
          logger.error("[PreviewPane] 读取媒体预览失败", {
            path,
            error: previewError instanceof Error ? previewError.message : String(previewError),
          });
          setError(
            isPreviewPaneMissingFileError(previewError)
              ? intl.formatMessage({ id: "codeViewer.fileMissing" })
              : previewError instanceof Error
                ? previewError.message
                : String(previewError),
          );
        })
        .finally(() => {
          if (!disposed && generation === mediaPreviewGenerationRef.current) {
            setLoadingMediaPreview(false);
          }
        });

    prepare();
    reprepareRef.current = () => {
      if (disposed || generation !== mediaPreviewGenerationRef.current) return;
      // 设备重连或长时间暂停后，Host 可能已释放旧 ID。重新核对当前服务与文件，
      // 只在收到新元数据后恢复下一次重试资格，避免坏文件或不支持的编码无限循环。
      if (preparedPreviewId && mediaPreviewService.release) {
        void mediaPreviewService.release({ previewId: preparedPreviewId }).catch(() => undefined);
      }
      preparedPreviewId = null;
      setLoadingMediaPreview(true);
      setMediaPreviewId(null);
      setMediaPreviewUrl(null);
      prepare();
    };
    return () => {
      disposed = true;
      reprepareRef.current = null;
      // 播放地址刷新可能晚于组件卸载，失效回调不能再修改下一条成果。
      mediaPreviewGenerationRef.current += 1;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      if (mediaRefreshTimerRef.current) clearTimeout(mediaRefreshTimerRef.current);
      mediaRefreshTimerRef.current = null;
      if (preparedPreviewId && mediaPreviewService?.release) {
        void mediaPreviewService.release({ previewId: preparedPreviewId }).catch(() => undefined);
      }
    };
  }, [intl, mediaPreviewService, path, kind]);

  const handleMediaError = useCallback(
    (event: SyntheticEvent<HTMLMediaElement>) => {
      const mediaElement = event.currentTarget;
      const refreshPlaybackUrl = mediaPreviewService?.refreshPlaybackUrl;
      if (!mediaPreviewId || !refreshPlaybackUrl) {
        setError(
          intl.formatMessage({
            id: resolveMediaPlaybackErrorMessageId(mediaElement.error?.code),
          }),
        );
        return;
      }
      if (mediaRefreshInFlightRef.current || mediaRefreshTimerRef.current) return;
      if (mediaRefreshAttemptedRef.current) {
        setError(intl.formatMessage({ id: "codeViewer.mediaLoadFailed" }));
        return;
      }

      mediaRefreshAttemptedRef.current = true;
      const generation = mediaPreviewGenerationRef.current;
      mediaPlaybackRestoreRef.current = {
        currentTime: Number.isFinite(mediaElement.currentTime) ? mediaElement.currentTime : 0,
        paused: mediaElement.paused,
        volume: mediaElement.volume,
        muted: mediaElement.muted,
      };
      setError(null);
      mediaRefreshTimerRef.current = setTimeout(() => {
        mediaRefreshTimerRef.current = null;
        if (generation !== mediaPreviewGenerationRef.current) return;
        mediaRefreshInFlightRef.current = true;
        void refreshPlaybackUrl({ previewId: mediaPreviewId })
          .then(({ url }) => {
            if (generation === mediaPreviewGenerationRef.current) setMediaPreviewUrl(url);
          })
          .catch(() => {
            if (generation === mediaPreviewGenerationRef.current) reprepareRef.current?.();
          })
          .finally(() => {
            if (generation === mediaPreviewGenerationRef.current) {
              mediaRefreshInFlightRef.current = false;
            }
          });
      }, 500);
    },
    [intl, mediaPreviewId, mediaPreviewService],
  );

  const handleMediaLoadedMetadata = useCallback((event: SyntheticEvent<HTMLMediaElement>) => {
    mediaRefreshAttemptedRef.current = false;
    const restore = mediaPlaybackRestoreRef.current;
    if (!restore) return;
    const mediaElement = event.currentTarget;
    mediaElement.volume = restore.volume;
    mediaElement.muted = restore.muted;
    try {
      mediaElement.currentTime = restore.currentTime;
    } catch {
      // 媒体元数据尚未完全就绪时由浏览器稍后继续处理，不阻断播放器加载。
    }
    if (!restore.paused) void mediaElement.play().catch(() => undefined);
    mediaPlaybackRestoreRef.current = null;
  }, []);

  if (loadingMediaPreview || (!error && !mediaPreviewUrl)) {
    if (inline)
      return (
        <div
          aria-label={mediaLabels.loading}
          role="status"
          className={
            mediaSource.kind === "video"
              ? "h-36 w-60 max-w-full rounded-xl bg-surface"
              : "h-9 w-full rounded-full bg-surface"
          }
        />
      );
    return <div className="p-3 text-ui-base text-foreground-subtle">{mediaLabels.loading}</div>;
  }

  if (error || !mediaPreviewUrl) {
    // 成果列表已有打开入口，浏览器不支持的编解码器仍可用本地应用打开。
    if (inline) return null;
    return (
      <div className="p-3 text-ui-base text-destructive" role="alert">
        {error ?? mediaLabels.unavailable}
      </div>
    );
  }

  return (
    <div
      className={
        inline
          ? "flex min-w-0 max-w-full items-center"
          : "flex h-full min-h-0 items-center justify-center overflow-auto bg-background p-6"
      }
    >
      {mediaSource.kind === "video" ? (
        <video
          controls
          playsInline
          className={
            inline
              ? "block h-auto w-auto max-w-full max-h-[min(20rem,50svh)] rounded-xl object-contain"
              : "max-h-full max-w-full rounded-lg"
          }
          preload="metadata"
          src={mediaPreviewUrl}
          aria-label={mediaSource.title}
          onError={handleMediaError}
          onLoadedMetadata={handleMediaLoadedMetadata}
        >
          {mediaLabels.unsupported}
        </video>
      ) : (
        <audio
          controls
          className={inline ? "block h-9 w-full min-w-0" : "w-full max-w-2xl"}
          preload="metadata"
          src={mediaPreviewUrl}
          aria-label={mediaSource.title}
          onError={handleMediaError}
          onLoadedMetadata={handleMediaLoadedMetadata}
        >
          {mediaLabels.unsupported}
        </audio>
      )}
    </div>
  );
}
