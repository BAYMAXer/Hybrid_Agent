import type { FinishApi, FinishRequest, FinishOptions, FinishResult, BrowserObservation } from './agent-contracts';

/** B 独立验收。构造函数不读取 Chrome 或模型设置；模型能力经 options 注入。 */
export declare class FinishService implements FinishApi {
  requestFinish(request: FinishRequest, options: FinishOptions): Promise<FinishResult>;
  getCodeProof(instruction: string, observation: BrowserObservation): { answer: string } | null;
}
