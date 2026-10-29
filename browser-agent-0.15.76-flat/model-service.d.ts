/** 模型接口 v1。A/B 只依赖 ModelApi；C 负责配置、协议、鉴权和底层适配。
 * 三个方法统一返回 ModelResult，模型或网络错误不等于业务判断失败。
 * 本层不执行浏览器动作、不推进任务、不管理记忆，也不自动重试。
 */
export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
/** 支持的 JSON Schema 子集。未知关键字（包括 $ref）会在请求模型前被拒绝。 */
export interface OutputSchema {
  type?: 'object' | 'array' | 'string' | 'number' | 'integer' | 'boolean' | 'null' | Array<'object' | 'array' | 'string' | 'number' | 'integer' | 'boolean' | 'null'>;
  properties?: Record<string, OutputSchema>;
  required?: string[];
  additionalProperties?: boolean | OutputSchema;
  items?: OutputSchema;
  enum?: Json[];
  const?: Json;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  minItems?: number;
  maxItems?: number;
  anyOf?: OutputSchema[];
  oneOf?: OutputSchema[];
  description?: string;
  title?: string;
  $schema?: string;
}
export interface ModelImage {
  imageId: string;
  /** PNG/JPEG/WebP 的内联 data URL；不接受本地路径或远程图片链接，不写入调用日志。 */
  dataUrl: string;
  observationId?: string;
  /** 建议标明 current、previous-action、two-actions-ago，避免混淆当前和历史截图。 */
  label?: string;
  width?: number;
  height?: number;
}
export interface CallOptions {
  trace?: { taskId?: string; stepId?: string; actionId?: string; observationId?: string };
  signal?: AbortSignal;
  /** 默认决策/定位 180000 ms。判决按 purpose 限制：readiness 2500、route 5000、action 12000，语义 Jev 120000 / VLM 45000 ms。 */
  timeoutMs?: number;
  /** Unix 毫秒时间戳；与 timeoutMs 取更早期限。 */
  deadlineAt?: number;
  /** 默认决策 2048、定位 256、判定 768；允许 1..16384。 */
  maxOutputTokens?: number;
}
export type ModelErrorCode = 'INVALID_ARGUMENT' | 'NOT_CONFIGURED' | 'UNSUPPORTED_PROTOCOL' |
  'TIMEOUT' | 'CANCELLED' | 'HTTP_ERROR' | 'NETWORK_ERROR' | 'INVALID_RESPONSE' |
  'INVALID_JSON' | 'SCHEMA_MISMATCH' | 'OUTPUT_TRUNCATED' | 'REFUSED' | 'PROVIDER_ERROR' | 'INTERNAL_ERROR';
export interface CallMeta {
  apiVersion: 'model-api.v1';
  callId: string;
  role: 'decision' | 'grounding' | 'judge';
  purpose: string;
  durationMs: number;
  usage: { inputTokens: number | null; outputTokens: number | null; totalTokens: number | null } | null;
  trace: NonNullable<CallOptions['trace']>;
}
export type ModelResult<T> =
  | { ok: true; data: T; meta: CallMeta }
  | { ok: false; error: { code: ModelErrorCode; message: string; retryable: boolean; status?: number }; meta: CallMeta };
export interface DecisionRequest {
  purpose: 'plan' | 'act' | 'replan' | 'summarize' | 'custom';
  systemPrompt: string;
  /** A 组装的任务、当前目标、AX Tree（可访问性树）、结构化记忆等 JSON 数据。 */
  input: Json;
  /** 0..3 张；DOM 通常仅当前截图，GUI 可加两张历史图，顺序和 label 由调用者确定。 */
  images?: ModelImage[];
  /** 必填；输出只有通过此结构校验才返回 ok:true。规划和动作的业务结构由 A/B 约定。 */
  /** 最多 64 个 anyOf/oneOf 分支、16 层嵌套、2000 个 schema 节点，序列化后不超过 64000 字符。 */
  outputSchema: OutputSchema;
}
export interface GroundingRequest { target: string; image: ModelImage }
export interface GroundingData {
  status: 'found' | 'not_found';
  point: { x: number; y: number } | null;
  /** 坐标相对整张输入截图，范围 0..1000；B 转换为视口 CSS 坐标并检查页面是否变化。 */
  coordinateSpace: 'normalized_1000';
  imageId: string;
  observationId?: string;
}
export interface JudgeRequest {
  purpose: 'route' | 'readiness' | 'action' | 'subgoal' | 'task' | 'knowledge' | 'custom';
  input: Json;
  images?: ModelImage[];
  questions: Record<string, {
    description: string;
    /** 2..16 个业务选项，值为判定标准；C 自动补充 unknown，不足证据时使用。 */
    options: Record<string, string>;
  }>;
}
export interface JudgeData {
  /** 原生 Jev 概率与 VLM JSON 均转为此结构，不向 A/B 暴露协议差异。
   * unknown 是有效判断，不是 API 错误；Jev 不返回解释时 reason 可为空。
   * 不为 VLM 编造概率。判定不替代 B 的执行回执或下载完成事件。
   */
  /** 合并版客户端对 VLM 要求具体 evidence；原生 Jev confidence 来自已校验的概率。
   * 生产默认与原 Windows/Studio 入口一致，采用最高概率标签；显式 threshold
   * 使用 0.9 概率、0.15 间隔。两种模式均保留完整概率及严格响应校验。
   */
  answers: Record<string, { value: string; reason: string; evidence?: string[]; confidence?: number;
    /** Native Jev diagnostics are retained even when threshold selection returns unknown. */
    top_label?: string; top_probability?: number; probabilities?: Record<string, number>; margin?: number;
    confident?: boolean; selection_policy?: 'threshold' | 'maximum_probability'; entropy_confidence?: number }>;
}
export interface ModelApi {
  /** 规划、逐步决策、重规划和记忆整理共用；不代为执行模型提出的动作。 */
  callDecisionModel<T extends Json = Json>(request: DecisionRequest, options?: CallOptions): Promise<ModelResult<T>>;
  /** 显式未找到目标仍为 ok:true/status:not_found；畸形或越界坐标返回错误。 */
  callGroundingModel(request: GroundingRequest, options?: CallOptions): Promise<ModelResult<GroundingData>>;
  /** 一次调用可批量回答 1..16 个问题；原生 Jev 与替代 VLM 使用同一输入输出。 */
  callJudgeModel(request: JudgeRequest, options?: CallOptions): Promise<ModelResult<JudgeData>>;
}
export const API_VERSION: 'model-api.v1';
export class ModelService implements ModelApi {
  constructor(backend: {
    getProfile(role: 'decision' | 'grounding' | 'judge'): unknown | Promise<unknown>;
    complete?(profile: unknown, messages: unknown[], limits: unknown): Promise<{content: string; usage?: unknown}>;
    systemOne?(profile: unknown, payload: unknown, limits: unknown): Promise<unknown>;
    judgeThreshold?: number;
    judgeMargin?: number;
    judgeSelectionPolicy?: 'threshold' | 'maximum_probability';
    requireEvidence?: boolean;
    /** Task-scoped cancellation/deadline; per-call options cannot extend these. */
    signal?: AbortSignal;
    deadlineAt?: number;
    onCall?(meta: CallMeta): void;
  });
  callDecisionModel<T extends Json = Json>(request: DecisionRequest, options?: CallOptions): Promise<ModelResult<T>>;
  callGroundingModel(request: GroundingRequest, options?: CallOptions): Promise<ModelResult<GroundingData>>;
  callJudgeModel(request: JudgeRequest, options?: CallOptions): Promise<ModelResult<JudgeData>>;
}
