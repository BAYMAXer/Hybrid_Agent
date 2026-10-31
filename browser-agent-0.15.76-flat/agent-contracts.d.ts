import type { Json, ModelApi, ModelErrorCode, CallOptions, CallMeta } from './model-service';

export interface BrowserObservation {
  snapshot_id: string;
  tab_id?: number;
  window_id?: number;
  task_tabs?: Array<{tab_id:number;url:string;title:string}>;
  url: string;
  title: string;
  snapshot: string;
  visible_text?: string;
  viewport?: { width: number; height: number; [key: string]: unknown };
  screenshot?: string | { mime_type?: string; data_base64?: string; data_url?: string; dataUrl?: string };
  nodes?: Array<{ref:string;role:string;name:string;value?:string;checked?:boolean;selected?:boolean;disabled?:boolean;focused?:boolean;href?:string;rect?:{x:number;y:number;width:number;height:number}}>;
  ready?: string | boolean;
  document_id?: string;
  document_token?: string;
  page_readiness?: {loading:boolean;reason?:string};
}
export interface BrowserAction {
  action_id: string;
  observation_id: string;
  /** Local immutable goal attribution, assigned by the framework, not the model. */
  plan_step_id?: string;
  plan_revision?: number;
  tool: string;
  arguments: Record<string, Json>;
  reason?: string;
  origin?: 'framework';
}

export interface CompletionCriterion {
  id: string;
  kind: 'page' | 'download';
  description: string;
  required: boolean;
  download?: { filename?: string; url?: string; minCount?: number };
}
export interface Plan {
  schemaVersion: 'plan.v1';
  revision: number;
  /** 原始任务始终优先；计划不能增加用户未要求的工作。 */
  objective: string;
  steps: Array<{ id: string; goal: string; doneWhen: string; verification?: Array<{kind:'visual'|'url_equals'|'url_host'|'text_present'|'element_state'|'download_complete';url?:string;host?:string;text?:string;name?:string;role?:string;states?:Record<string,boolean>;criterion_id?:string}> }>;
  completion: { description: string; criteria: CompletionCriterion[] };
  knowledgeRefs: Array<{ id: string; summary: string; source?: string }>;
}
export interface ActionResult {
  action_id: string;
  status: 'executed' | 'rejected' | 'failed' | 'uncertain';
  error?: string;
  dispatched?: boolean;
  error_code?: string;
  error_phase?: string;
  execution_diagnostic?: {
    code: string;
    phase: string;
    stage: string;
    dispatch_state: 'not_dispatched' | 'possibly_dispatched' | 'unknown';
    dispatched?: boolean;
    error_type: string;
    detail: string;
    bridge_operation?: string;
    dispatch_phase?: string;
  };
}
export interface MemoryRecord {
  schemaVersion: 'memory.v1';
  kind: 'action' | 'review' | 'checkpoint' | 'finish' | 'replan' | 'legacy';
  at: string;
  taskId: string;
  planRevision: number | null;
  planStepId: string | null;
  actionId: string | null;
  observationId: string | null;
  status: string;
  summary: string;
  /** 已派发动作与模型建议是不同来源，不能把建议写成已验证事实。 */
  action?: Pick<BrowserAction, 'tool' | 'arguments'>;
  execution?: ActionResult;
  errorCode?: string;
  subgoal?: { status: Verdict; reason: string };
}
export interface DownloadReceipt {
  download_id: number;
  state: 'complete' | 'in_progress' | 'interrupted';
  source: 'chrome.downloads';
  source_task_id?: string;
  source_action_id: string;
  attribution: 'exact_url' | 'tab_request' | 'task_event' | string;
  filename: string;
  exists: boolean;
  bytes_received: number;
  danger: string;
  url?: string;
  final_url?: string;
}
export type Verdict = 'passed' | 'failed' | 'pending' | 'unknown';
export interface FinishRequest {
  taskId: string;
  instruction: string;
  plan: Plan;
  answer: string;
  observation: BrowserObservation;
  downloads: DownloadReceipt[];
  requiresDownload: boolean;
  /** 集成层根据已观察 URL / 导航回执提供，不能来自模型自报。 */
  navigationEvidence: Array<{ url: string; observed: boolean }>;
  sources?: Array<{ url: string; title?: string; visible_text?: string }>;
  /** 已独立验收通过（且有观察证据）的计划步骤 id；纯下载任务据此确认前置操作真的做完。 */
  verifiedSteps?: string[];
}
export interface FinishResult {
  status: Verdict;
  reason: string;
  checks: Array<{ id: string; status: Verdict; reason: string }>;
  evidence: { observationId: string; downloadIds: number[] };
  modelMeta?: CallMeta;
  /** 模型调用失败时 status=unknown，并保留 error，不伪装成验收 failed。 */
  error?: { code: ModelErrorCode; message: string; retryable: boolean; status?: number };
  codeProof?: Json;
}
export interface FinishOptions extends CallOptions { models: ModelApi }
export interface FinishApi {
  requestFinish(request: FinishRequest, options: FinishOptions): Promise<FinishResult>;
  /** 可选的确定性快速核查；返回候选答案后仍需调用 requestFinish 验收。 */
  getCodeProof?(instruction: string, observation: BrowserObservation): { answer: string } | null;
}
export interface KnowledgeProvider {
  retrieve(request: { taskId: string; instruction: string }): Promise<Plan['knowledgeRefs']>;
}

/** Observing requests a fresh read without an input action or another decision.
 * Internal pending_action is hidden from public responses while review_pending. */
export interface ReviewWaitState {
  review_pending: boolean;
  next_observation_at?: number | null;
  structured_memory?: Json;
}
