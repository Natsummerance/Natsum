// Reuse the original portable desktop functions. No Electron, cloud service,
// credential store, or complete createLocalServices graph is instantiated.
export {createTempTextAttachment} from "../../frontend/gloom-app/packages/desktop/src/main/tempTextAttachment.js";
export {materializeWorkflowArtifactFile,WORKFLOW_ARTIFACT_FILE_MAX_BYTES} from "../../frontend/gloom-app/packages/desktop/src/main/workflowArtifactFile.js";
export {isDockerAvailable,listDockerContainers} from "../../frontend/gloom-app/packages/server/src/remote/docker-detect.js";
export {listWSLDistros} from "../../frontend/gloom-app/packages/server/src/remote/wsl-detect.js";
export {listSSHConfigAliasesFromLocalConfig} from "../../frontend/gloom-app/packages/services/src/system/sshConfigAlias.js";
