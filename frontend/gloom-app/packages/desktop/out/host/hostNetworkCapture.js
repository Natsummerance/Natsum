import { HostResponseTypes } from "@gloom/shared";
import { createNodeNetworkCapture } from "@gloom/shared/node";
import { localRuntimeNetworkCapture } from "@gloom/services/node";
export function createHostNetworkCapture(port) {
    const send = (batch) => {
        try {
            port?.postMessage({ type: HostResponseTypes.NetworkCaptureBatch, batch });
        }
        catch {
            /* 观测丢弃，不影响 Host 主链路 */
        }
    };
    const nodeCapture = createNodeNetworkCapture("host", send);
    return {
        setCaptureId(captureId) {
            nodeCapture.setCaptureId(captureId);
            localRuntimeNetworkCapture.setCaptureId(captureId, captureId ? send : undefined);
        },
    };
}
//# sourceMappingURL=hostNetworkCapture.js.map