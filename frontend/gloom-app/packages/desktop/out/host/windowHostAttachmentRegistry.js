export function createWindowHostAttachmentRegistry(options) {
    const attachments = new Map();
    function disposeTracked(tracked) {
        if (tracked.disposed) {
            return;
        }
        tracked.disposed = true;
        tracked.handle.dispose();
    }
    function attach(params) {
        if (params.clientMode === "web-remote-replayable" && params.scope.kind === "source-settings") {
            throw new Error("Source settings attachments are Desktop-only");
        }
        // scope 必须先由 Host registry 验证；验证失败时不能影响同 attachmentId 的现有端口。
        const resolved = options.resolveScope(params.scope);
        const exposedParams = {
            ...params,
            services: resolved.services,
            generation: resolved.generation,
            ...(resolved.capabilities !== undefined ? { capabilities: resolved.capabilities } : {}),
        };
        const handle = options.expose(exposedParams);
        const tracked = {
            params: exposedParams,
            handle,
            disposed: false,
        };
        const previous = attachments.get(params.attachmentId);
        attachments.set(params.attachmentId, tracked);
        if (previous) {
            disposeTracked(previous);
        }
        params.port.once("close", () => {
            if (attachments.get(params.attachmentId) !== tracked) {
                return;
            }
            attachments.delete(params.attachmentId);
            disposeTracked(tracked);
        });
    }
    function detach(attachmentId) {
        const tracked = attachments.get(attachmentId);
        if (!tracked) {
            return;
        }
        attachments.delete(attachmentId);
        disposeTracked(tracked);
    }
    function detachStaleRemoteSessionAttachments(remoteSessionId, currentGeneration) {
        for (const [attachmentId, tracked] of attachments) {
            if (tracked.params.scope.kind !== "remote" ||
                tracked.params.scope.remoteSessionId !== remoteSessionId ||
                tracked.params.generation === currentGeneration) {
                continue;
            }
            attachments.delete(attachmentId);
            disposeTracked(tracked);
        }
    }
    function detachRemoteSessionAttachments(remoteSessionId) {
        for (const [attachmentId, tracked] of attachments) {
            if (tracked.params.scope.kind !== "remote" ||
                tracked.params.scope.remoteSessionId !== remoteSessionId) {
                continue;
            }
            attachments.delete(attachmentId);
            disposeTracked(tracked);
        }
    }
    function detachSourceSettingsAttachments(sourceServerId) {
        for (const [attachmentId, tracked] of attachments) {
            if (tracked.params.scope.kind !== "source-settings" ||
                tracked.params.scope.sourceServerId !== sourceServerId) {
                continue;
            }
            attachments.delete(attachmentId);
            disposeTracked(tracked);
        }
    }
    return {
        attach,
        detach,
        detachRemoteSessionAttachments,
        detachSourceSettingsAttachments,
        detachStaleRemoteSessionAttachments,
        size: () => attachments.size,
        list: () => Array.from(attachments.values(), (tracked) => ({
            requestId: tracked.params.requestId,
            attachmentId: tracked.params.attachmentId,
            clientMode: tracked.params.clientMode,
            scope: tracked.params.scope,
            generation: tracked.params.generation,
        })),
        dispose() {
            for (const tracked of attachments.values()) {
                disposeTracked(tracked);
            }
            attachments.clear();
        },
    };
}
//# sourceMappingURL=windowHostAttachmentRegistry.js.map