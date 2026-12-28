export interface NatsumWorkflowContract {
  importDefinition(workspace: string, file: File): Promise<void>;
  inspect(workspace: string, name: string, scope: string): Promise<{digest:string; reads:boolean; commands:string[];requiresCommandConfirmation?:boolean}>;
  launch(workspace: string, request: {name:string; scope:string; args:Record<string,unknown>},
    consent:{digest:string; allowWorkspace:boolean; allowCommands:boolean;autoCommands?:boolean}):Promise<{sessionId:string; runId:string; toolCallId:string}>;
}
