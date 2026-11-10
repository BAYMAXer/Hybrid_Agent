// test-model-config.mjs — 模拟扩展 planner 的真实调用，验证决策模型能否输出合规 JSON 计划
const EP = 'http://10.44.101.62:8094/v1/chat/completions';
const MODEL = 'Qwen3.6-27B';

async function call(body, label) {
  try {
    const r = await fetch(EP, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(60000),
    });
    const j = await r.json();
    const content = j.choices?.[0]?.message?.content || '';
    const reasoning = j.choices?.[0]?.message?.reasoning_content || '';
    console.log(`\n=== ${label} ===`);
    console.log('finish_reason:', j.choices?.[0]?.finish_reason);
    console.log('reasoning_content len:', reasoning.length);
    console.log('content (first 300):', JSON.stringify(content.slice(0, 300)));
    return content;
  } catch (e) {
    console.log(`\n=== ${label} === FAILED: ${e.message}`);
    return '';
  }
}

const prompt = '输出一个 JSON 对象，格式 {"objective": string, "steps": [{"id": string, "goal": string, "doneWhen": string}]}，主题：打开 example.com 并读标题。只输出 JSON，不要其它文字。';

// 1) 无任何 thinking 参数（基本盘）
await call({ model: MODEL, messages: [{ role: 'user', content: prompt }], max_tokens: 500, temperature: 0.1 }, 'no thinking flags');

// 2) chat_template_kwargs.enable_thinking=false（扩展对 vLLM 的做法）
await call({ model: MODEL, messages: [{ role: 'user', content: prompt }], max_tokens: 500, temperature: 0.1, chat_template_kwargs: { enable_thinking: false } }, 'chat_template_kwargs.enable_thinking=false');

// 3) enable_thinking=false 顶层（dashscope 风格）
await call({ model: MODEL, messages: [{ role: 'user', content: prompt }], max_tokens: 500, temperature: 0.1, enable_thinking: false }, 'top-level enable_thinking=false');
