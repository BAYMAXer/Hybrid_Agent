import type { ModelImage } from './model-service';
import type { BrowserObservation, BrowserAction } from './agent-contracts';
export type { BrowserObservation, BrowserAction } from './agent-contracts';

/** B 维护的浏览器接口。浏览器动作沿用现有 snake_case 字段，避免破坏任务协议。 */
export interface CaptureOptions {
  deadlineAt?: number;
  waitForPdf?: boolean;
  shouldContinue?: () => boolean;
  onProgress?: (event: { status: 'loading' | 'timeout'; kind: 'pdf' }) => void;
}
/** 实际对象由后台按标签创建，并负责绑定授权范围；A 不需要创建执行器。 */
export declare class BrowserService {
  observe(options?: { includeScreenshot?: boolean; captureOptions?: CaptureOptions }): Promise<BrowserObservation>;
  /** 返回值是底层派发回执，不保证页面动作生效或任务完成。错误保留 code/dispatched。 */
  executeAction(action: BrowserAction): Promise<unknown>;
  verifyObservation(observation: BrowserObservation): Promise<void>;
  isForeground(): Promise<boolean>;
  /** Local tasks capture the bound CDP tab without activating it; PNG is normalized to viewport CSS pixels. */
  captureScreenshot(observation: BrowserObservation, options?: CaptureOptions): Promise<{ mime_type: 'image/png' | 'image/jpeg'; data_base64: string }>;
  toModelImage(observation: BrowserObservation, options?: { label?: string }): ModelImage | null;
  bind(tabId: number, allowedOrigins: string[]): Promise<void>;
  detach(): Promise<void>;
  /** Assigned by the worker for this exact task, not all browser tabs. */
  taskTabIds?: Set<number>;
  /** Worker grants this only to the task's newly created about:blank tab; navigation revokes it. */
  allowBlankStart?: boolean;
}
