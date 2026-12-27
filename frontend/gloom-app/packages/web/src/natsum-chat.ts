import {localValue,requestLocal} from "./natsum-workspace.js";
export {natsumPath,natsumCredentials,localValue,requestLocal} from "./natsum-workspace.js";
import type { NatsumTaskList } from "../../ui/src/NatsumIntegration.js";
type GloomTaskListQuery = Parameters<NatsumTaskList["listTaskList"]>[0];
type WindowHostControllerTaskListResult = Awaited<ReturnType<NatsumTaskList["listTaskList"]>>;
import { createTextAttachments, inputWithAttachments, withAttachmentUpload, type TextAttachment } from "./natsum-text-attachments.js";
import {parseV4VisibleSlashCommand} from "@gloom/shared/gloom-protocol-v4";
import { createModes, parsePlanCommand, type PlanReceipt } from "./natsum-modes.js";
import {effectiveExecutor,hasSessionFeature,openSettingsCommand,slashCatalog,watchCommandPlugins} from "./natsum-capabilities.js";
import type { WorkspaceInfo } from "./natsum-files.js";
import type { createPreferences } from "./natsum-preferences.js";
import type { LocalConversation, LocalSnapshot } from "../../ui/src/v4/NatsumConversation.js";
import {workflowProjectionFor} from "./natsum-workflow/index.js";
import type { createNatsumModelService } from "./natsum-model-service.js";
import {createNatsumProjects, type NatsumProjectService} from "./natsum-projects.js";

import {admitRunMode,applyTurnUsage,guide,isManualCompaction,mergeSession,reconnectableEvents,syncSessionRuns,writesFiles,stopRun,type ActiveRun,sessionActivity,workspaceReview,sessionRows, interactionQueue, type Session, type LocalTurn, type SideSession,
  type ServerRun,type RunningSummary,type LocalQueue,type RunSnapshot,type WorkflowRequest,type Summary} from "./natsum-conversation/index.js";
export {sessionRows, toGloomRows, isTeamCall, type Approval, type Question, type ToolEvent, type LocalTurn,type Summary} from "./natsum-conversation/index.js";
const queueCommands=new Set(["lockQueueItemEdit","releaseQueueItemEdit","editQueueItem","applyQueueItemsConfig",
  "deleteQueueItem","sendQueuedNow","reorderQueueItem","setAutoDrain","setFollowupMode"]);
const makeSession = (): Session => ({ id: crypto.randomUUID(), turns: [] });
export function createChat(info: WorkspaceInfo, models: ReturnType<typeof createNatsumModelService>, side?: SideSession,
    preferences?:ReturnType<typeof createPreferences>["adapter"]) {
  const root = info.root;
  const saved = new Map<string, Summary>();
  const removed = new Set<string>();
  let executor = side?.executor ?? "auto";
  const fileRpc=<T>(method:string,params:object)=>localValue<T>("gloom",{service:"agent",method,args:[params],executor});
  let opening = false;
  let disposed = false;
  let generation = 0;
  let selectedFile: string | undefined;
  const interactions = interactionQueue();
  const catalog = slashCatalog(info,publish);
  // 中止 HTTP 订阅与停止内核分开。切换视图不能把服务端已接收的轮次写成已中断。
  const detached = Symbol("detach");
  const otherRunning = new Map<string,RunningSummary>();
  let fileRevision = 0;
  const canAttach = (): boolean => ["read-only", "workspace-write", "danger-full-access"].includes(modes.adapter.getSnapshot().permissions?.currentValue ?? "");
  const sessions = new Map<string, Session>();
  let serverRuns = new Map<string,ServerRun>();
  const runSequences = new Map<string,number>();
  let restoringRun = false;
  let historyRevision = -1;
  // 服务端队列投影（原生 QueueState）：只保留当前会话的项，空队列不进入快照。
  let queueState: LocalQueue | undefined;
  function projectQueue(sid:string,next:LocalQueue|undefined){
    if(disposed||current.id!==sid)return;
    guide(active?.turn,next?.guidedInput);
    // Do not replace a just-edited queue with a snapshot started before the write.
    if(next?.revision!==undefined && queueState?.revision!==undefined && next.revision<queueState.revision)return;
    queueState=next;
  }
  const draftChoices = new Map<string, {selection: ReturnType<typeof models.getSelection>; executor: string}>();
  const listeners = new Set<() => void>();
  const projectListeners = new Set<(evt: {channel: string}) => void>();
  const taskListListeners = new Set<() => void>();
  let taskListRevision = 0;
  let current: Session = side ?? makeSession();
  const textFiles = {
    ...createTextAttachments(() => current.id),
    async read({sessionId,ref,signal}:{sessionId:string;ref:string;signal?:AbortSignal}) {
      signal?.throwIfAborted();
      if (sessionId !== current.id) throw new Error("附件所属会话已切换");
      const file = current.turns.flatMap(turn=>turn.textAttachments ?? []).find(item=>item.ref===ref);
      if (!file) throw new Error("此会话找不到该文本附件");
      // 二进制附件（截图粘贴、图片/文档选择）的内容在 dataBase64；按真实字节与媒体
      // 类型读回，时间线与消息流的图片预览才能渲染。纯文本附件保持原路径。
      if (file.dataBase64) {
        const binary=Uint8Array.from(atob(file.dataBase64),character=>character.charCodeAt(0));
        return {bytes:binary,mediaType:file.mediaType??file.mime};
      }
      return {bytes:new TextEncoder().encode(file.text),mediaType:file.mime};
    },
  };
  let notice = "";
  let active: ActiveRun | undefined;
  // 工作流运行投影由服务侧 conversationWorkflowRunsV4 提供（events 表归约）；
  // 本地会话没有 v4 快照，运行卡与目录从这里取数。
  const projection = workflowProjectionFor(() => current, publish);
  const refreshWorkflowRuns = projection.refresh;
  const refreshProjects = () => {
    taskListRevision++;
    for (const fn of projectListeners) fn({ channel: "state:projects" });
    for (const fn of taskListListeners) fn();
  };
  const modes = createModes(localValue, (sessionId,planExecutor) => {
    if (sessionId===current.id && planExecutor) executor=planExecutor;
    if (!canAttach()) selectedFile = undefined;
    publish();
  }, { executor:()=>executor,supports:(id,preset,feature)=>hasSessionFeature(info,id,preset,feature) });
  const plugins=watchCommandPlugins(preferences,publish);
  const {feature,refreshActivity,refreshGoal,goalAction,submitGoal,activityView,ownsGoal,exportSession,beforeSend}=sessionActivity({
    info,models,modes,saved,publish,restoreServerRuns,pluginEnabled:plugins.enabled,
    get generation(){return generation;},get selectedFile(){return selectedFile;},get ready():boolean{return view.ready;},
    get busy(){return opening||!!active||serverRuns.get(current.id)?.state==="running";},
    get current(){return current;},get executor(){return executor;},get disposed(){return disposed;},
    get notice(){return notice;},set notice(value){notice=value;},
  });
  const review=workspaceReview(info.root,sid=>!disposed&&current.id===sid,publish);
  function snapshot() {
    const state = current.turns.at(-1)?.state;
    const {mode,activity}=activityView();
    const workflowView=projection.snapshot();
    const phase: LocalSnapshot["phase"] = state === "failed" ? "error" : state ?? "draft";
    const queueItems = queueState?.items.filter(item => (item as {sessionId?: string}).sessionId === current.id) ?? [];
    return { sessionId: current.id, mode, selectionSideSessions:current.selectionSideSessions, ...(historyRevision>=0?{historyRevision}:{}), goalSupported:!side && feature("goals"),
      slashCommands:catalog.commands(current.id,executor,mode.preset??"standard",models.getSelection(),effectiveExecutor(executor,current.turns.at(-1)),feature),
      activity, executor, selectedFile, ...interactions.first(), fileRevision, turns: [...current.turns], rows: sessionRows(current,workflowView.workflowRuns?.runs),
      ...(queueItems.length || queueState?.followupMode==="guide" ? {queue: {...queueState!, items: queueItems}} : {}),
      ...workflowView,...review.snapshot(current,saved.get(current.id)?.title),
      // queueable：turn 运行期间仍允许提交（新消息入队）；与 ready 的差别只在 active 锁。
      ready: models.canSend() && !active && !opening && (!info.modesEnabled || (mode.connected && !mode.locked)),
      // 运行锁只冻结模式修改，追加消息必须能抵达服务端队列。
      queueable: info.runsEnabled && models.canSend() && !opening && (!info.modesEnabled || (mode.connected && (!mode.locked || mode.running===true))),
      phase,
      notice: active?.stopError || (active?.stopping && state==="running" ? "正在停止…" : notice) || mode.error || (selectedFile ? "已附加 " + selectedFile.split("/").pop() : undefined) };
  }
  let view = snapshot();
  function publish() {
    if(!disposed&&view.sessionId!==current.id)void review.refresh(current.id);
    view = snapshot();
    for (const fn of listeners) fn();
  }
  function cacheSession(loaded:Session):Session{
    const previous=sessions.get(loaded.id)??(current.id===loaded.id?current:undefined);
    const result=mergeSession(previous,loaded,active?.turn);
    sessions.set(loaded.id,result);
    return result;
  }
  async function refreshCurrentHistory(){
    const id=current.id;
    if(!info.historyEnabled||(!side&&!saved.has(id)))return;
    const loaded=await localValue<Session>('history',{op:'load',sessionId:id});
    if(disposed||current.id!==id||loaded.id!==id)return;
    current=cacheSession(loaded);publish();
  }
  const stopSelection = models.subscribeSelection(publish);
  void review.refresh(current.id);
  if (info.modesEnabled) void modes.bind(current.id);
  async function restoreList() {
    if (side || !info.historyEnabled) return;
    try {
      const nextSaved=new Map<string,Summary>();
      for (let offset = 0; ; offset += 200) {
        const { sessions: page } = await localValue<{sessions: Summary[]}>("history", {op: "list", limit: 200, offset});
        for (const summary of page) nextSaved.set(summary.id, summary);
        if (page.length < 200) break;
      }
      const metadata=await localValue<{taskId:string;title:string;archived?:boolean;pinned?:boolean;deleted?:boolean;unreadAt?:number}[]>("gloom",{service:"tasks",method:"listTaskMetas",executor});
      removed.clear();
      for(const {taskId,...meta} of metadata){const prior=nextSaved.get(taskId);if(prior)nextSaved.set(taskId,{...prior,...meta});}
      saved.clear();for(const [id,summary] of nextSaved)saved.set(id,summary);
      for(const meta of metadata)if(meta.deleted){removed.add(meta.taskId);sessions.delete(meta.taskId);}
      if(removed.has(current.id) && !active){current=makeSession();if(info.modesEnabled)await modes.bind(current.id);}
      refreshProjects();
      publish();
    } catch { notice = "无法读取本机历史记录"; publish(); }
  }
  const listing = restoreList();
  if(info.runsEnabled)void restoreServerRuns(true);
  const runPolling=info.runsEnabled ? setInterval(()=>{if(!opening&&!disposed)void restoreServerRuns();},2000) : undefined;
  function restoreInteractions(state:RunSnapshot,sessionId:string){
    interactions.restoreRuns(state,sessionId,runSequences,active?.turn.id);
  }
  function progress(turn:LocalTurn,filesChanged:boolean) {
    if(filesChanged)fileRevision++;
    void refreshActivity();
    if(turn.workflowStep)void refreshWorkflowRuns();
  }
  let interactionTimer: ReturnType<typeof setTimeout> | undefined;
  let workerRevision = 0;
  const pollInteractions = async (): Promise<void> => {
    let delay = 10000;
    try {
      const sid=current.id;
      const next=await localValue<Pick<RunSnapshot,"pendingApprovals"|"pendingQuestions"|"historyRevision">&{activeJobs:number}>(
        "gloom",{service:"runtime",method:"state",args:[{sessionId:sid}]});
      if(!disposed && current.id===sid) {
        // 运行服务开启时它已持有后台问答，避免双通道重复唤醒同一张卡。
        if(!info.runsEnabled)interactions.restoreLegacy(next,sid,active?.turn.id);
        if(next.historyRevision!==workerRevision) {
          workerRevision=next.historyRevision;
          await restoreList();
          await refreshCurrentHistory();
        }
        publish();
      }
      if (next.activeJobs) delay=1000;
    } catch { /* 工作区连接状态由公共服务管理。 */ }
    if (!disposed) interactionTimer = setTimeout(() => void pollInteractions(), delay);
  };
  void pollInteractions();
  async function restoreServerRuns(initial=false){
    if(restoringRun||disposed)return;
    restoringRun=true;
    const version=initial?++generation:generation;
    if(initial){opening=true;publish();}
    try{
      const watched=active?.owned?active:undefined;
      const state=await localValue<RunSnapshot>("runs",{op:"snapshot",sessionId:current.id,watch:true,requestId:active?.turn.id});
      await listing;
      if(disposed||version!==generation)return;
      // 精确监视仍会包含已结算的轮次。对端编辑重跑或删除后，旧请求才会从当前分支消失。
      if(watched && active===watched && !state.runs.some(r=>r.sessionId===current.id&&r.requestId===watched.turn.id)){
        watched.controller.abort(detached);
        active=undefined;
        interactions.finish(watched.turn.id);
        current.turns=current.turns.filter(turn=>turn.id!==watched.turn.id);
        serverRuns.delete(current.id);
        historyRevision=-1;
        modes.lock(false);
      }
      projectQueue(current.id,state.queue);
      if(info.modesEnabled && (state.modeRevision??0)>modes.adapter.getSnapshot().revision)void modes.refresh(current.id).catch(()=>{});
      if(state.historyRevision!==historyRevision){historyRevision=state.historyRevision;await restoreList();if(disposed||version!==generation)return;await refreshCurrentHistory();if(disposed||version!==generation)return;void refreshActivity();if(current.turns.some(t=>t.workflowStep))void refreshWorkflowRuns();}
      // 旧快照如果晚于回答和结算到达，不能拿里面的 running 再订阅一次原任务。
      const fresh=state.runs.filter(row=>row.sessionId===current.id && row.sequence>=(runSequences.get(row.requestId)??0));
      syncSessionRuns(current,active,fresh,runSequences,progress);
      const previous=[...otherRunning.values()].map(r=>r.requestId).join();
      otherRunning.clear();
      for(const summary of side ? [] : state.otherRunning??[]){
        otherRunning.set(summary.sessionId,summary);
        if(!saved.has(summary.sessionId))saved.set(summary.sessionId,{id:summary.sessionId,title:summary.title,
          createdAt:summary.started,updatedAt:summary.started,turnCount:1});
      }
      if(previous!==[...otherRunning.values()].map(r=>r.requestId).join())refreshProjects();
      restoreInteractions(state,current.id);
      if(active)return;
      const running=fresh.filter(item=>item.state==="running"||item.backgroundActive).sort((a,b)=>b.started-a.started);
      serverRuns=new Map(running.slice().reverse().map(item=>[item.sessionId,item]));
      const run=running[0];
      if(!run){
        // 仅首次恢复窗口时可自动回到正在运行的任务。显式新建的空白会话不能被轮询抢走。
        if(!side && initial && !current.turns.length && !current.nativeRows?.length && otherRunning.size){
          const latest=[...otherRunning.values()].sort((a,b)=>b.started-a.started)[0];
          if(latest)await openSession(latest.sessionId);
        }
        return;
      }
      if(run.state!=="running"&&current.turns.some(turn=>turn.id===run.requestId))return;
      let session:Session={id:run.sessionId,turns:[]};
      if(info.historyEnabled)try{session=await localValue<Session>("history",{op:"load",sessionId:run.sessionId});}catch{/* An active first turn is not in settled history yet. */}
      if(disposed||version!==generation||active)return;
      const turn:LocalTurn={...run,id:run.requestId};
      const replacing=(run as ServerRun&{replacesTurnId?:string}).replacesTurnId;
      if(replacing)session.turns=session.turns.filter(t=>t.id!==replacing);
      runSequences.set(turn.id,run.sequence);
      const index=session.turns.findIndex(item=>item.id===turn.id);
      if(index<0)session.turns.push(turn);else session.turns[index]=turn;
      current=cacheSession(session);session=current;
      executor=turn.requestedExecutor??turn.executor??"auto";
      models.modelSelectionService.applyNatsumSelection({providerId:turn.provider||"oMLX",modelId:turn.model,...(turn.effort?{options:{reasoningLevel:turn.effort}}:{})});
      if(info.modesEnabled)await modes.bind(session.id);
      if(disposed||version!==generation)return;
      restoreInteractions(state,session.id);
      if(run.state==="running"){
        const controller=new AbortController();active={controller,turn,owned:true};modes.lock(true);
        void execute(session,turn,controller,false,undefined,run.sequence);
      }
      refreshProjects();
      void refreshActivity();
    }catch(error){console.error("[natsum-restore]",error);}
    finally{restoringRun=false;if(!disposed&&version===generation){if(initial)opening=false;publish();}}
  }
  async function sharedSession(id: string): Promise<Session | undefined> {
    if (id === current.id) return current;
    const memory = sessions.get(id);
    if (!info.historyEnabled) return memory;
    await listing;
    // 已保存工作流在服务端先启动，导航可能早于下一轮列表刷新。
    if (!saved.has(id)&&!memory&&!serverRuns.has(id)) {
      const state=await localValue<RunSnapshot>("runs",{op:"snapshot",sessionId:id});
      const run=state.runs.find(item=>item.sessionId===id && item.state==="running");
      if (run) serverRuns.set(id,run);
      else await restoreList();
      if(!saved.has(id)&&!run)return undefined;
    }
    let loaded:Session;
    try{loaded = await localValue<Session>("history", {op:"load", sessionId:id});}
    catch(error){const run=serverRuns.get(id);if(!run)throw error;loaded={id,turns:[]};}
    const running=serverRuns.get(id);
    if(running&&!loaded.turns.some(turn=>turn.id===running.requestId))loaded.turns.push({...running,id:running.requestId});
    if (loaded.id !== id || !Array.isArray(loaded.turns) || loaded.sessionKind==="selection_side_chat") throw new Error("历史会话无效");
    return cacheSession(loaded);
  }
  async function openSession(id?: string): Promise<boolean> {
    if(side)return side.id===id;
    if (id === current.id && !opening) return true;
    if (active && !active.owned) { notice = "正在提交，请稍候"; publish(); return false; }
    const version = ++generation;
    opening = true;
    publish();
    try {
      let state:RunSnapshot|undefined;
      if (id && info.runsEnabled) {
        state=await localValue<RunSnapshot>("runs",{op:"snapshot",sessionId:id,watch:true});
        if (version!==generation||disposed)return false;
        const foreground=state.runs.find(t=>t.sessionId===id&&t.state==="running");
        if(foreground)serverRuns.set(id,foreground);else serverRuns.delete(id);
      }
      const next = id ? await sharedSession(id) : makeSession();
      if (version !== generation || disposed) return false;
      if (!next) throw new Error("会话不可用");
      if (current.turns.length) draftChoices.set(current.id, {selection:models.getSelection(),executor});
      if(active){
        const turn=active.turn;
        otherRunning.set(current.id,{sessionId:current.id,requestId:turn.id,title:(turn.workflowStep?.name||turn.text).slice(0,80),started:turn.started,state:turn.state});
        active.controller.abort(detached);
        active=undefined;
      }
      interactions.clear();
      queueState=state?.queue;
      if(state)historyRevision=state.historyRevision;
      current = next;
      otherRunning.delete(next.id);
      if(state)restoreInteractions(state,next.id);
      modes.lock(false);
      const draft = draftChoices.get(next.id);
      const last = next.turns.at(-1);
      const selection = draft?.selection;
      if (selection && models.modelSelectionService?.applyNatsumSelection) {
        models.modelSelectionService.applyNatsumSelection({providerId:selection.provider,modelId:selection.id,
          ...(selection.effort ? {options:{reasoningLevel:selection.effort}} : {})});
      } else if (last?.model && models.modelSelectionService?.applyNatsumSelection) {
        models.modelSelectionService.applyNatsumSelection({providerId:last.provider || "oMLX",modelId:last.model,
          ...(last.effort ? {options:{reasoningLevel:last.effort}} : {})});
      }
      if (last) executor = draft?.executor ?? last.requestedExecutor ?? last.executor ?? "auto";
      selectedFile = undefined;
      notice = "";
      if (info.modesEnabled) await modes.bind(current.id);
      if(version!==generation||disposed)return false;
      const run=serverRuns.get(current.id);
      if(info.runsEnabled&&run&&run.state==="running"){
        const turn=current.turns.find(item=>item.id===run.requestId)??{...run,id:run.requestId};
        Object.assign(turn,run,{id:run.requestId});runSequences.set(turn.id,run.sequence);
        if(!current.turns.includes(turn))current.turns.push(turn);
        const controller=new AbortController();active={controller,turn,owned:true};modes.lock(true);
        void execute(current,turn,controller,false,undefined,run.sequence);
      }
      return version===generation;
    } catch (error) {
      if (version === generation) notice = error instanceof Error ? error.message : "会话打开失败";
      return false;
    } finally {
      if (version === generation) { opening = false; publish();refreshProjects();void refreshWorkflowRuns();void refreshActivity(); }
    }
  }
  async function execute(session: Session, turn: LocalTurn, controller: AbortController, workflow: boolean, roleHistory?: WorkflowRequest["messages"],fromSequence?:number, planReceipt?:PlanReceipt) {
    const modeRevision=modes.adapter.getSnapshot().revision;
    let serverOwned=fromSequence!==undefined;
    const messages = roleHistory ? roleHistory.map(message=>({...message})) : session.turns.filter(t => t.state === "completedSuccess" && !t.controlOnly && t.compaction?.origin !== "manual").flatMap(t => [
      ...(t.origin === "backgroundResult" ? [] : [{ role: "user", content: t.workflowStep?.name || inputWithAttachments(t) }]),
      ...(t.answer ? [{ role: "assistant", content: t.answer }] : []),
    ]);
    if (!roleHistory) messages.push({ role: "user", content: inputWithAttachments(turn) });
    try {
      const response = fromSequence!==undefined ? undefined : await withAttachmentUpload(session.id,info.runsEnabled?turn.textAttachments:undefined,fileRpc,uploaded=>{
        const submission=requestLocal("chat", { provider: turn.provider, model: turn.model, effort: turn.effort, executor:turn.requestedExecutor, task: workflow ? "workflow" : "chat",
        ...(info.modesEnabled ? { sessionId: session.id, modeRevision } : {}),
        ...(turn.selectedFile ? {selectedFile: turn.selectedFile} : {}),
        ...(info.runsEnabled?{clientTurn:{text:turn.text,textAttachments:uploaded,conversationQuotes:turn.conversationQuotes,
          sharedContextRefs:turn.sharedContextRefs,workflowStep:turn.workflowStep,selectedFile:turn.selectedFile,started:turn.started}}:{}),
        messages, requestId: turn.id }, controller.signal);
        if(active?.turn===turn)active.submission=submission;
        return submission;
      },controller.signal);
      if(planReceipt && response?.ok){planReceipt("sent");planReceipt=undefined;}
      serverOwned ||= response?.headers.get("X-Natsum-Run-Owner")==="server";
      if(active?.turn===turn)active.owned=serverOwned;
      if(response?.ok && active?.turn===turn && current.id===session.id){
        admitRunMode(turn,response.headers);
        publish();
      }
      for await (const event of reconnectableEvents<RunSnapshot>({
        get disposed(){return disposed;},set notice(value:string){notice=value;},runSequences,restoreInteractions,progress,publish,
      },session.id,response,turn,controller,serverOwned,fromSequence)) {
        if(controller.signal.reason===detached)return;
        if(event.kind==="settled" || controller.signal.aborted && turn.state!=="running")break;
        if(event.kind==="run_end"&&event.turn){Object.assign(turn,event.turn,{id:turn.id});publish();continue;}
        if (event.kind === "heartbeat") continue;
        if(event.kind==="mode"&&current===session)void modes.refresh(session.id).catch(()=>{});
        if (event.kind === "steer"){guide(turn,event);publish();continue;}
        if (event.kind === "native"&&event.compaction)turn.compaction=event.compaction;
        if(event.kind==="native" && (event.method==="turn/plan/updated" || event.params?.update?.sessionUpdate==="plan"
          || ["todo/write","goal/change"].includes(event.params?.event?.type)))void refreshActivity();
        if (event.kind === "tool") {
          turn.tools ??= [];
          const i = turn.tools.findIndex(t => t.id === event.id);
          const prior=turn.tools[i];
          const merged={...prior,...event,name:event.name==="native_tool"&&prior?prior.name:event.name,
            answerOffset:prior?.answerOffset??event.answerOffset,reasoningOffset:prior?.reasoningOffset??event.reasoningOffset,
            started:prior?.started??event.started,input:event.input??prior?.input};
          if(i<0)turn.tools.push(merged);
          else turn.tools[i]=merged;
          if (event.state === "succeeded" && writesFiles(merged.name)) fileRevision++;
          if(current===session && /^(?:todo_?write|write_todos|update_plan|agent|subagent|task|spawn_agent|wait_agent)$/i.test(event.name))void refreshActivity();
          if (event.name === "workflow" && (event.state === "succeeded" || event.state === "failed")) void refreshWorkflowRuns();
        }
        if (event.kind === "approval" && event.requestId === turn.id) interactions.push({kind:"approval",value:event});
        if (event.kind === "question" && event.requestId === turn.id) interactions.push({kind:"question",value:event});
        if (event.kind === "approval_end" || event.kind === "question_end") interactions.end(event.kind==="approval_end"?"approval":"question",turn.id,event.id);
        if (event.kind === "error") throw new Error(event.message || "推理失败");
        if (event.kind === "done") {
          if(event.cancelled){turn.state="completedInterrupted";break;}
          if (!turn.answer&&!turn.tools?.length&&!turn.compaction&&!isManualCompaction(turn))
            throw new Error("模型结束时没有返回正文或工具结果");
          turn.state = "completedSuccess";
          break;
        }
        if (event.kind === "usage") applyTurnUsage(turn,event);
        if (event.kind === "text" || event.kind === "reasoning") {
          if (typeof event.text !== "string") throw new Error("模型返回了无效的文本片段");
          turn.firstToken ??= Date.now();
          if (event.kind === "text") turn.answer += event.text;
          else turn.reasoning += event.text;
        }
        publish();
      }
      if (turn.state === "running") throw new Error("模型流意外断开，未自动重试");
    } catch (error) {
      if(!disposed && controller.signal.reason!==detached && !(controller.signal.aborted && turn.state!=="running")){
        if(turn.state==="running")turn.state = controller.signal.aborted ? "completedInterrupted" : "failed";
        turn.error ??= controller.signal.aborted ? "已请求停止，状态待确认" : String(error instanceof Error ? error.message : error);
      }
    } finally {
      planReceipt?.("blocked");
      if(!disposed && controller.signal.reason!==detached && active?.turn===turn){
      serverOwned ||= active.owned===true;
      if(!turn.backgroundActive)interactions.finish(turn.id);
      if(serverRuns.get(session.id)?.requestId===turn.id)serverRuns.delete(session.id);
      turn.ended ??= Date.now();
      for (const tool of serverOwned?[]:turn.tools ?? []) {
        if (tool.state === "running") { tool.state = "cancelled"; tool.ended = turn.ended; }
      }
      if(planReceipt && !serverOwned){session.turns=session.turns.filter(t=>t!==turn);notice=turn.error??"计划未提交，请重新确认";}
      else if (info.historyEnabled && !serverOwned) {
        try {
          await localValue("history", { op: "append", sessionId: session.id, turn, expectedTurnCount: session.turns.length - 1 });
        } catch (error) {
          notice = "本轮暂未保存 · " + (error instanceof Error ? error.message : "请检查历史服务");
        }
      }
      // 先取回退出计划后的授权，再解锁。旧窗口的结算不能解开新运行或新会话。
      if(info.modesEnabled&&current.id===session.id&&active?.turn===turn&&modes.refreshAfter(turn))await modes.bind(session.id);
      if (active?.turn === turn){active=undefined;modes.lock(false);}
      if(current.id===session.id)void refreshActivity();
      if(current.id===session.id && (workflow || turn.workflowStep))void refreshWorkflowRuns();
      publish();
      refreshProjects();
      }
    }
  }
  function start(text:string, selected:Omit<WorkflowRequest,"messages"> & {messages?:WorkflowRequest["messages"]}, workflow:boolean,
    textAttachments?:TextAttachment[],sharedContextRefs?:LocalTurn["sharedContextRefs"],conversationQuotes?:LocalTurn["conversationQuotes"], planReceipt?:PlanReceipt) {
      const turn: LocalTurn = { id: crypto.randomUUID(), text, answer: "", reasoning: "",
        ...(conversationQuotes?.length ? {conversationQuotes} : {}),
        ...(textAttachments?.length ? {textAttachments} : {}),...(sharedContextRefs?.length?{sharedContextRefs}:{}),
        ...(selected.workflowStep ? {workflowStep: selected.workflowStep} : {}),
        ...(selectedFile ? {selectedFile} : {}),
        provider: selected.provider, model: selected.model, effort: selected.effort, requestedExecutor:selected.executor, started: Date.now(), state: "running" };
      const controller = new AbortController();
      active = { controller, turn };
      modes.lock(true);
      selectedFile = undefined;
      current.turns.push(turn);
      sessions.set(current.id, current);
      notice = "";
      publish();
      refreshProjects();
      return {turn, settled:execute(current, turn, controller, workflow, selected.messages, undefined, planReceipt)};
  }
  async function editQueue(type:string,payload:Record<string,unknown>){
    const sessionId=current.id;
    try{
      await chat.command?.({type,payload,sessionId,commandId:crypto.randomUUID(),clientId:"natsum-ui",issuedAt:Date.now()});
    }catch(error){
      if(sessionId===current.id)notice=error instanceof Error?error.message:"队列操作未完成";
      void restoreServerRuns();publish();
    }
  }
  const chat: Omit<LocalConversation, "getSnapshot" | "send"> & {
    getSnapshot: () => typeof view;
    textFiles: typeof textFiles;
    beginWorkflowTurn(prompt:string, input:WorkflowRequest): Promise<LocalTurn>;
    send(text: string, options?: Parameters<LocalConversation["send"]>[1], workflow?: boolean): ReturnType<LocalConversation["send"]>;
  } = {
    textFiles,
    refreshSlashCommands(){void catalog.refresh(!active && !opening && models.canSend());},
    refreshAfterFollowUp(sessionId){if(!disposed && current.id===sessionId)void restoreServerRuns();},
    async changeGoal(action,objective){
      if(info.runsEnabled&&action==="create"&&objective)return await submitGoal(objective)==="sent";
      return goalAction(action,objective);
    },
    fileRewindPreview(sessionId,target){
      const executor=current.turns.find(turn=>turn.id===target.entityId)?.executor;
      return localValue("gloom",{service:"agent",method:"conversationFileRewindPreviewV4",executor,
        args:[{sessionId,target,localRow:true}]});
    },
    fileChanges(sessionId,target) {
      const executor=current.turns.find(turn=>turn.id===target.entityId)?.executor;
      return localValue("gloom",{service:"agent",method:"conversationFileChangesV4",executor,
        args:[{sessionId,target,localRow:true}]});
    },
    getSnapshot: () => view,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    select(id) { void openSession(id); },
    async command({ type, payload, sessionId, commandId, clientId, issuedAt, baseRevision, baseLogEpoch }) {
      if(sessionId&&queueCommands.has(type)){
        const expectedRevision=sessionId===current.id?queueState?.revision:undefined;
        const result=await localValue<LocalQueue&{commandId:string;status:string}>("runs",{
          op:"queueCommand",sessionId,type,payload,commandId,clientId,
          ...(expectedRevision!==undefined && type!=="releaseQueueItemEdit"?{expectedRevision}:{}),
        });
        projectQueue(sessionId,result);
        publish();
        return {commandId:result.commandId,status:result.status,revisionAtDecision:result.revision??0};
      }
      const receipt=await localValue<Record<string,unknown>>("gloom",{
        service:"agent",method:"sendConversationCommandV4",executor,
        args:[{sessionId,localRow:true,workspacePath:info.root,
          envelope:{sessionId,type,payload,commandId,clientId,issuedAt,baseRevision,baseLogEpoch}}],
      });
      const result=receipt?.result as {type?:string;sessionId?:string}|undefined;
      if(sessionId===current.id&&review.applies(type))await review.refresh(current.id);
      if(type==="renameSession")await restoreList();
      if(sessionId===current.id&&type==="discardSharedContext")await refreshCurrentHistory();
      if(sessionId===current.id&&result?.type==="createSelectionSideSession")void refreshCurrentHistory().catch(()=>{});
      if(type==="forkAssistant"&&result?.type==="forkAssistant"&&result.sessionId){
        await restoreList();
        if(current.id===sessionId)await openSession(result.sessionId);
      }
      if(sessionId===current.id && ["retryTurn","editUserQuery","applyFileRewind","stopSubagent"].includes(type)){
        if(type==="applyFileRewind")fileRevision++;
        if(type!=="stopSubagent")await refreshCurrentHistory();
        void refreshActivity();void restoreServerRuns();publish();
      }
      if(sessionId===current.id && ["resumeWorkflowRun","amendWorkflowRunSettings","startSavedWorkflow","cancelBackgroundWork"].includes(type)){
        void restoreServerRuns();void refreshWorkflowRuns();
      }
      return receipt ?? null;
    },
    async beginWorkflowTurn(prompt, input) {
      if (!view.ready || active || !prompt.trim()) throw new Error("当前会话尚未就绪或已有任务在进行");
      if (input.messages.at(-1)?.role !== "user" || input.messages.at(-1)?.content!==prompt) {
        throw new Error("工作流角色上下文与本次输入不一致");
      }
      const {turn, settled} = start(prompt, input, true);
      await settled;
      return turn;
    },
    async send(text, options, workflow = false) {
      const selected = models.getSelection();
      const sessionId = current.id;
      const pending=beforeSend();
      if(pending&&!await pending)return "blocked";
      // busyNow：本轮仍在运行（本端发起或服务端拥有）时，提交走服务端队列而不是被拒绝。
      const busyNow = Boolean(active) || serverRuns.get(sessionId)?.state==="running";
      const held=!busyNow && !view.queue?.autoDrain && Boolean(view.queue?.items.length);
      if (!selected || opening || (!view.ready && !(busyNow&&view.queueable))) return "blocked";
      if (!text.trim() && !options?.attachments?.length && !options?.conversationQuotes?.length) return "blocked";
      let attachments: TextAttachment[];
      try {
        attachments = textFiles.resolve(sessionId, options?.attachments ?? []);
      } catch (error) {
        notice = error instanceof Error ? error.message : "附件读取失败";
        publish();
        return "blocked";
      }
      const plain=!workflow && !attachments.length && !options?.conversationQuotes?.length && !options?.sharedContextRefs?.length && !selectedFile;
      const requestedPlan=workflow?undefined:parsePlanCommand(text),plan=plain?requestedPlan:undefined;
      if(requestedPlan&&!modes.canPlan()){
        notice="此内核或预设不支持计划模式";publish();return "blocked";
      }
      if (plain) {
        if(/^\/workflow\s*$/i.test(text.trim())){
          if(!feature("workflow")){notice="此内核或预设不支持工作流";publish();return "blocked";}
          window.dispatchEvent(new Event("natsum:open-workflows"));return "sent";
        }
        const archive=/^\/export(?:\s+(md|markdown|zip))?$/i.exec(text.trim());
        if(executor==="dsh"&&archive){
          try{await exportSession(/^(md|markdown)$/i.test(archive[1]??""));return "sent";}
          catch(error){notice=error instanceof Error?error.message:"导出失败";publish();return "blocked";}
        }
        const name=text.trim().slice(1);
        if(view.slashCommands.some(c=>c.name===name&&c.source!=="custom") && openSettingsCommand(text))return "sent";
        const command=parseV4VisibleSlashCommand(text);
        if(command?.kind==="compact"){
          if(!feature("nativeCompaction")){notice="此内核或预设不支持压缩";publish();return "blocked";}
          text=text.trim().replace(/^\/(?:compress|compact)\b/i,"/compact");
        }
        if(command && command.kind!=="compact"){
          const edit=/^\/(?:goal|target)\s+(?:edit|replace)\s+([\s\S]+)$/i.exec(text.trim());
          const action=command.kind==="resumeGoal"?"resume":command.kind==="unsupportedGoal"?command.action:
            command.kind==="emptyGoal"?"show":edit?"edit":"create";
          const objective=command.kind==="sendGoalCommand"?edit?.[1]??command.objective:undefined;
          if(action==="create" && objective && (info.runsEnabled || busyNow || held || options?.heldQueueDisposition)){
            if(held && !options?.heldQueueDisposition)return "confirmationRequired";
            return submitGoal(objective,options);
          }
          if(busyNow && action!=="pause" && action!=="show"){notice="请先等待当前任务完成";publish();return "blocked";}
          const native=ownsGoal();
          if(!await goalAction(action,objective))return "blocked";
          if(native || action!=="create" || !objective)return "sent";
          text=objective;
        }
        if(plan){
          const backend=executor,error=await modes.plan(plan.active,sessionId,feature("planMode"));
          if(disposed||sessionId!==current.id)return "blocked";
          if(error||backend!==executor||!plan.prompt){notice=error??(backend!==executor?"内核已切换，请重新确认":"");publish();return notice?"blocked":"sent";}
          text=plan.prompt;
        }
      }
      if (!text.trim()) text = !attachments.length ? "请查看所引用的内容。" : attachments.every(file => file.mime.startsWith("image/")) ? "请查看所附图片。" : "请查看所附文件。";
      const conversationQuotes=options?.conversationQuotes;
      const compact=held && plain && /^\/compact(?:\s|$)/i.test(text);
      if(held && !compact && !options?.heldQueueDisposition)return "confirmationRequired";
      if (busyNow || held || options?.heldQueueDisposition) {
        if (!info.runsEnabled) {
          notice = "请等当前回复结束或停止接收后再发送";
          publish();
          return "blocked";
        }
        // 原生 queue 语义：turn 运行期间的新消息入服务端队列，当前轮收口后自动派发；
        // 队列投影随响应更新，撤回/立即发送/排序/恢复走同一 runs 端点。
        try {
          const queuedMode=info.modesEnabled?modes.queuedMode():{};
          const queued = await withAttachmentUpload(sessionId,attachments,fileRpc,uploaded=>localValue<LocalQueue>("runs", {op: "enqueue", sessionId, item: {
            requestId: crypto.randomUUID(), text, ...(conversationQuotes?.length ? {conversationQuotes} : {}),
            ...(options?.requestedDelivery?{requestedDelivery:options.requestedDelivery}:{}),
            ...(busyNow && options?.requestedDelivery==="startNow"?{expectedForegroundExecutionId:active?.turn.id??serverRuns.get(sessionId)?.requestId}:{}),
            ...(options?.heldQueueDisposition?{heldQueueDisposition:options.heldQueueDisposition,expectedHeldQueueItemIds:options.expectedHeldQueueItemIds}:{}),
            ...(uploaded?.length ? {textAttachments: uploaded} : {}),...(options?.sharedContextRefs?.length?{sharedContextRefs:options.sharedContextRefs}:{}),
            provider: selected.provider, model: selected.id,
            ...(selected.effort ? {effort: selected.effort} : {}),
            executor, task: workflow ? "workflow" : "chat", ...queuedMode,
            ...(selectedFile ? {selectedFile} : {}),
            started: Date.now(),
          }}));
          projectQueue(sessionId,queued);
          if(options?.heldQueueDisposition || options?.requestedDelivery==="startNow")void restoreServerRuns();
          if(sessionId!==current.id)return "sent";
          selectedFile = undefined;
          notice = "";
          publish();
        } catch (error) {
          if (sessionId===current.id && ["guard.heldQueueConfirmationStale","heldQueueDispositionRequired"].includes((error as {code:string}).code)){
            await restoreServerRuns();
            return current.id===sessionId && view.queue?.items.length && !view.queue.autoDrain ? "confirmationRequired" : "blocked";
          }
          if(sessionId===current.id)notice = error instanceof Error ? error.message : "排队失败";
          publish();
          return "blocked";
        }
        for (const file of attachments) textFiles.release(sessionId, file.ref);
        return "sent";
      }
      const submit=(receipt?:PlanReceipt)=>start(text,{model:selected.id,provider:selected.provider,effort:selected.effort,executor},workflow,attachments,options?.sharedContextRefs,conversationQuotes,receipt);
      if(plan?.prompt)return new Promise<"sent"|"blocked">(resolve=>{submit(resolve);});
      submit();
      for (const file of attachments) textFiles.release(sessionId,file.ref);
      return "sent";
    },
    stop(requestId) { return stopRun(requestId && requestId!==active?.turn.id ? undefined : active,restoreServerRuns,publish); },
    deleteQueueItem(queueItemId:string){return editQueue("deleteQueueItem",{queueItemId});},
    sendQueueNow(queueItemId:string){return editQueue("sendQueuedNow",{queueItemId});},
    moveQueueItem(queueItemId:string,beforeQueueItemId:string|null){return editQueue("reorderQueueItem",{queueItemId,beforeQueueItemId});},
    resumeQueue(){return editQueue("setAutoDrain",{autoDrain:true});},
    // 阻塞交互应答：原生 PermissionDialog/ElicitationDialog 经此接通 /approval 与 /question。
    respondApproval(requestId, id, allow, feedback) {
      return interactions.respond("approval",requestId,id,()=>localValue("approval",{requestId,id,allow,...(feedback?{feedback}:{})})).then(publish);
    },
    respondQuestion(requestId, id, answers, cancelled) {
      return interactions.respond("question",requestId,id,()=>localValue("question",{requestId,id,answers,...(cancelled?{cancelled:true}:{})})).then(publish);
    },
  };
  const projects = createNatsumProjects(localValue, refreshProjects);
  const projectService: NatsumProjectService = {
    ...projects,
    deleteProject: async (id:string, hostId?:string) => {
      const project=(await projects.readProjects({includeDeleted:true})).find(item=>item.id===id && item.hostId===(hostId||"local"));
      await projects.deleteProject(id,hostId);
      if (project?.roots.some(item=>item.rootPath===root) && info.defaultRoot && info.defaultRoot!==root)
        window.dispatchEvent(new CustomEvent("natsum:workspace-removed",{detail:{root:info.defaultRoot}}));
    },
    prepareSession: async (params?: Parameters<typeof projects.prepareSession>[0]) => {
      if (params?.projectId) return projects.prepareSession(params);
      // Natsum 的普通新建沿用当前已授权目录，不分配一个尚未登记的 Gloom CLI 草稿目录。
      const project = (await projects.readProjects()).find(item => item.roots.some(item => item.rootPath === root));
      return project ? projects.prepareSession({projectId:project.id}) : {workspacePath:root,projectId:null,additionalDirectories:[]};
    },
    readTree: async (params?: Parameters<typeof projects.readTree>[0]) => {
      await listing;
      const tree = await projects.readTree(params);
      const project = (await projects.readProjects({includeDeleted:true})).find(item => item.hostId === "local" && item.roots.some(item => item.rootPath === root));
      const projectId = (id:string) => tree.tasks.find(item => item.taskId === id && item.workspacePath === root)?.projectId ?? project?.id ?? null;
      const archived = [...saved.values()].filter(s => !s.deleted && !sessions.has(s.id)).map(s => ({
        taskId: s.id, traceId: s.id, title: s.title, workspacePath: root, createdAt: s.createdAt, updatedAt: s.updatedAt,
        mode: "default" as const, projectId: projectId(s.id), hostId: "local", archived: !!s.archived, pinned: !!s.pinned, unreadAt:s.unreadAt,
      }));
      const live = [...sessions.values()].filter(s=>!saved.get(s.id)?.deleted&&(s.turns.length||saved.has(s.id))).map(s => {
      const first = s.turns[0], last = s.turns.at(-1);
      const meta=saved.get(s.id);
      return { taskId: s.id, traceId: s.id, title: meta?.title ?? first?.workflowStep?.name ?? first?.text.slice(0, 80) ?? s.id, workspacePath: root,
        createdAt: meta?.createdAt ?? first!.started, updatedAt: last?.ended ?? last?.started ?? meta!.updatedAt, mode: "default" as const, model: last?.model,
        thoughtLevel: last?.effort, projectId: projectId(s.id), hostId: "local", archived: !!meta?.archived, pinned: !!meta?.pinned, unreadAt:meta?.unreadAt };
      });
      const overlay = [...live, ...archived];
      return {...tree, tasks: [...tree.tasks.filter(item => !overlay.some(local => local.taskId === item.taskId && local.workspacePath === item.workspacePath)), ...overlay].sort((a,b) => b.updatedAt - a.updatedAt)};
    },
  };
  type SearchSummary = Summary & {searchSnippet?: string; searchSnippets?: string[]};
  const liveSearch = (session: Session, query: string): SearchSummary | undefined => {
    const first = session.turns[0], last = session.turns.at(-1);
    if (!first || !last) return undefined;
    const meta=saved.get(session.id);
    if(meta?.deleted || removed.has(session.id))return undefined;
    const title = meta?.title ?? first.workflowStep?.name ?? first.text.slice(0, 80), needle = query.trim().toLocaleLowerCase();
    let matched = !needle || title.toLocaleLowerCase().includes(needle);
    const searchSnippets: string[] = [];
    if (needle) for (const turn of session.turns) for (const body of [turn.text, turn.answer]) {
      const index = body.toLocaleLowerCase().indexOf(needle);
      if (index < 0) continue;
      matched = true;
      if (searchSnippets.length < 4) {
        const start = Math.max(0, index - 45), end = Math.min(body.length, index + needle.length + 75);
        const snippet = `${start ? "..." : ""}${body.slice(start, end).replace(/\s+/g, " ").trim()}${end < body.length ? "..." : ""}`;
        if (snippet && !searchSnippets.includes(snippet)) searchSnippets.push(snippet);
      }
    }
    if (!matched) return undefined;
    return {...meta,id: session.id, title, createdAt: first.started, updatedAt: last.ended ?? last.started,
      turnCount: session.turns.length, ...(searchSnippets.length ? {searchSnippet: searchSnippets[0], searchSnippets} : {})};
  };
  function sharedSessions(): Summary[] {
    const summaries = new Map(saved);
    for (const session of sessions.values()) {
      const summary = liveSearch(session, "");
      if (summary) summaries.set(session.id, summary);
    }
    return [...summaries.values()].filter(row=>!row.deleted).sort((a,b)=>b.updatedAt-a.updatedAt || a.id.localeCompare(b.id));
  }
  async function searchSharedSessions(search: string): Promise<SearchSummary[]> {
      const matched = new Map<string, SearchSummary>();
      if (info.historyEnabled) {
        for (let offset = 0; ; offset += 200) {
          const page = await localValue<{sessions: SearchSummary[]; hasMore: boolean}>("history", {op: "search", query: search, limit: 200, offset});
          for (const summary of page.sessions) {const meta=saved.get(summary.id);if(!meta?.deleted && !removed.has(summary.id))matched.set(summary.id,{...summary,...meta});}
          if (!page.hasMore) break;
        }
      }
      // A loaded session can contain new or unsaved turns. Its current state overrides its persisted search record.
      for (const session of sessions.values()) {
        // Native import-only hits belong to the native search owner. Empty
        // host Runs must not erase them or fabricate searchable user turns.
        if(!session.nativeRows)matched.delete(session.id);
        const summary = liveSearch(session, search);
        if (summary) matched.set(summary.id, summary);
      }
      return [...matched.values()].sort((a,b)=>b.updatedAt-a.updatedAt || a.id.localeCompare(b.id));
  }
  // This narrow adapter is used only by Command Center's task hook, never installed as the global Gloom controller.
  const windowControllerService = {
    getRevision: () => taskListRevision,
    subscribe(fn: () => void) { taskListListeners.add(fn); return () => taskListListeners.delete(fn); },
    async listTaskList(query: GloomTaskListQuery): Promise<WindowHostControllerTaskListResult> {
      if (query.workspaceScopes !== "host" && !query.workspaceScopes.some(scope => scope.workspacePath === root && !scope.workspaceIdentity))
        return {items: [], total: 0, hasMore: false};
      if (query.taskIds?.length === 0)
        return {items: [], total: 0, hasMore: false};
      const search = query.search?.trim() ?? "";
      const matches = await searchSharedSessions(search);
      const allowedIds = query.taskIds ? new Set(query.taskIds) : undefined;
      const records = matches.filter(item => !item.deleted && (!allowedIds || allowedIds.has(item.id)) && (query.kind==="archived"?item.archived:query.kind==="pinned"?item.pinned:!item.archived))
        .sort((a, b) => (query.sortBy === "created" ? b.createdAt - a.createdAt : b.updatedAt - a.updatedAt) || a.id.localeCompare(b.id));
      const limit = query.limit ?? records.length;
      const tree = await projects.readTree({includeDeleted:true});
      const project = tree.projects.find(item=>item.roots.some(item=>item.rootPath===root));
      const items = records.slice(0, limit).map(item => {
        const live = sessions.get(item.id)?.turns.at(-1);
        return {taskId: item.id, traceId: item.id, title: item.title, workspacePath: root,
          createdAt: item.createdAt, updatedAt: item.updatedAt, mode: "default" as const,
          ...(live ? {model: live.model, thoughtLevel: live.effort} : {}),
          projectId: tree.tasks.find(task=>task.taskId===item.id&&task.workspacePath===root)?.projectId ?? project?.id ?? null, hostId: "local", archived: !!item.archived, pinned: !!item.pinned, unreadAt:item.unreadAt,
          sourceAvailability: "online" as const,
          liveStatus: (otherRunning.has(item.id)||active?.turn.id===live?.id && !!active||serverRuns.has(item.id) ? "running" : live?.state === "failed" ? "error" : "idle") as "running" | "error" | "idle",
          ...(item.searchSnippet ? {searchSnippet: item.searchSnippet, searchSnippets: item.searchSnippets} : {})};
      });
      return {items, total: records.length, hasMore: records.length > limit};
    },
  };
  return { refreshSessions:async()=>{await restoreList();await refreshCurrentHistory();}, chat, projectService, windowControllerService, modes, publish,
    sharedSessions, sharedSession, searchSharedSessions, openSharedSession:openSession,
    async selectExecutor(value: string,sessionId=current.id):Promise<string|null> {
      const version=generation,from=executor;
      const valid=(selected=from)=>!disposed&&!active&&!opening&&version===generation&&current.id===sessionId&&executor===selected
        && (!info.modesEnabled||!modes.adapter.getSnapshot().locked)
        && (value==="auto"||value==="model"||info.executors?.some(e=>e.ready&&e.id===value));
      if(!valid())return "当前无法切换内核，请稍后重试";
      if(modes.adapter.getSnapshot().plan?.active && value!==from){
        const confirmed=modes.canPlan(value)?value:from;
        const error=await modes.selectPlanExecutor(sessionId,value);
        if(error)return error;
        if(!valid(confirmed))return "会话或内核已切换";
      }
      executor=value;notice="";
      publish();refreshGoal();
      return null;
    },
    attach(path?: string) {
      if (!active && (!path || canAttach())) {
        selectedFile = path;
        notice = "";
        publish();
      }
    },
    getView: () => view,
    onMessage(fn: (evt: {channel: string}) => void) {
      projectListeners.add(fn); return { dispose: () => projectListeners.delete(fn) };
    },
    dispose() { disposed=true;generation++;plugins.dispose?.();catalog.dispose();interactions.clear();if(runPolling)clearInterval(runPolling);if(interactionTimer)clearTimeout(interactionTimer);textFiles.clear();modes.dispose();stopSelection();active?.controller.abort();listeners.clear();projectListeners.clear();taskListListeners.clear(); },
  };
}
