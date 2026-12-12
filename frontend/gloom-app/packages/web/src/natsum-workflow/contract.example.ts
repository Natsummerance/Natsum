import type { NatsumWorkflowContract } from "./contract.js";

export function inspectWorkflow(service:NatsumWorkflowContract,workspace:string,name:string) {
  return service.inspect(workspace,name,"project");
}
