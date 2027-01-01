import type {ConversationRow, QueueState} from "@gloom/shared/gloom-protocol-v4";
import type {TextAttachment} from "../natsum-text-attachments.js";

export type ToolEvent = {
  id: string; name: string; summary: string; started: number; ended?: number; result?: string;
  /** 首次发起工具时，已到达的正文、思考长度（UTF-16 code units）。 */
  answerOffset?: number; reasoningOffset?: number;
  state: "running" | "succeeded" | "failed" | "denied" | "cancelled";
  parent?: string; step?: number; depth?: number; executor?: string; model?: string;
  role?: string; task?: string; input?: unknown;
  childSessionId?: string; parentToolUseId?: string; parentAgentId?: string;
  observedEdits?: {path:string; patches:{lines:string[]}[]}[];
};
export type Approval = {requestId: string; sessionId?: string; sequence?:number; id: string; callId: string; name: string; summary: string; preview: string; detail?: unknown};
export type Question = {requestId:string;sessionId?:string;sequence?:number;id:string;native?:{name?:string;preview?:unknown};questions:{
  id:string;question:string;header?:string;detail?:string;intent?:{kind:string;approve?:string;callId?:string};
  options?:{id:string;label:string;description?:string;kind?:string}[];multiple?:boolean;allowFreeText?:boolean;
}[]};
type WorkflowStep = { runId: string; name: string; actor: string; stepId: string;
  launch?: Extract<ConversationRow,{kind:"turnHeader"}>["workflowLaunch"] };
export interface LocalTurn {
  controlOnly?: boolean;
  /** 仅由运行宿主确认的原生后台投递，不是可重发的用户输入。 */
  origin?: "backgroundResult";
  originMeta?: Extract<ConversationRow,{kind:"turnHeader"}>["originMeta"];
  source?: Extract<ConversationRow,{kind:"userInput"}>["source"];
  inputOrigin?: "desktop"|"mobile";
  conversationQuotes?: import("@gloom/shared").ConversationSelectionText[];
  sharedContextRefs?:Array<{kind:"shared_context_import";context_id:string}>;
  filesReverted?: boolean;
  guidedInputs?: {
    inputId: string;
    requestId?: string;
    turnId: string;
    text: string;
    timestamp: number;
    inputOrigin: "desktop" | "mobile";
    afterToolCount?: number;
    delivery: "guide";
  }[];
  textAttachments?: TextAttachment[];
  workflowStep?: WorkflowStep;
  tools?: ToolEvent[];
  compaction?: {type:"compact";origin:"auto"|"manual";status:"running"|"success"|"cancelled"|"failed"|"noop";tokensBefore?:number;tokensAfter?:number;afterToolCount?:number};
  id: string;
  text: string;
  answer: string;
  reasoning: string;
  model: string;
  selectedFile?: string;
  provider?: string;
  executor?: string;
  requestedExecutor?: string;
  /** 同一请求的实际执行权限。恢复会话时不能用用户的默认授权替代。 */
  permission?: string;
  planActive?: boolean;
  modeRevision?: number;
  nativeMode?: string;
  approvalPrompts?: boolean;
  /** 由运行服务标注，目标正文不混入斜杠命令。 */
  inputKind?: "sendGoalCommand" | "sendText";
  sourceCommandId?: string;
  effort?: string;
  started: number;
  firstToken?: number;
  ended?: number;
  state: "running" | "completedSuccess" | "completedInterrupted" | "failed";
  usage?: Record<string, unknown>;
  modelCalls?: Array<{
    callId: string; state: "running" | "completed" | "failed" | "cancelled";
    startedAt: number; durationMs: number; firstTokenAt?: number; endedAt?: number;
    toolCallIds?: string[]; usage: Record<string, number>;
  }>;
  error?: string;
  backgroundActive?:boolean;
  backgroundTasks?:number;
}
type NativeLedger = {coveredRequestIds?:string[];observedHistoryRevision?:number;[key:string]:unknown};
export type Session = { id: string; turns: LocalTurn[]; nativeRows?:ConversationRow[];nativeImport?:NativeLedger;nativeLedger?:NativeLedger;
  selectionSideSessions?: Array<{id:string;updatedAt:number;hasMessages:boolean}>; sessionKind?: string; parentSessionId?: string };
export type SideSession = Session & {
  sessionKind: "selection_side_chat";
  parentSessionId: string;
  executor: string;
  selection: {providerId:string;modelId:string;options?:{reasoningLevel?:string}};
};
export type ServerRun=LocalTurn & {requestId:string;sessionId:string;sequence:number};
export type RunningSummary=Pick<ServerRun,"requestId"|"sessionId"|"started"|"state">&{title:string};
export type Guide=NonNullable<LocalTurn["guidedInputs"]>[number];
export type LocalQueue=QueueState & {revision?:number;followupMode?:"queue"|"guide";guidedInput?:Guide};
export type RunSnapshot={runs:ServerRun[];otherRunning?:RunningSummary[];pendingApprovals:Approval[];pendingQuestions:Question[];queue?:LocalQueue;historyRevision:number;modeRevision?:number};
export type WorkflowRequest = { workflowStep?: LocalTurn["workflowStep"];
  messages: readonly {role: "user" | "assistant" | "system"; content: string}[];
  model:string; provider:string; effort?:string; executor:string;
};
export type Summary = {id: string; title: string; createdAt: number; updatedAt: number; turnCount: number; archived?:boolean;pinned?:boolean;deleted?:boolean;unreadAt?:number};
