// The extension submits model inputs. Endpoints, credentials and provider options
// belong to the MCP process and are never included in bridge messages.
export const MAX_MODEL_MESSAGE_BYTES = 50 * 1024 * 1024;
const MAX_RESPONSE_BYTES = 2 * 1024 * 1024;
const MAX_TIMEOUT_MS = 180000;
const ROLE_DEFAULTS = {
  decision: 'Qwen3.6-27B',
  grounding: 'UI-Venus-2-9B',
  verification: 'd3-flash',
};

const failure = (code, status) => Object.assign(new Error(code), { code, status });
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const keysOnly = (obj, keys) => record(obj) && Object.keys(obj).every(k => keys.includes(k));
const boundedText = (s, max) => typeof s === 'string' && s.length > 0 && s.length <= max;
const imageData = s => boundedText(s, 16000000) && /^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(s);

function endpoint(value) {
  try {
    const url = new URL(value);
    const local = ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
    if ((!local || url.protocol !== 'http:') && url.protocol !== 'https:') return null;
    if (url.username || url.password || url.search || url.hash) return null;
    return url.href;
  } catch { return null; }
}

function loadRoles(env) {
  const configured = new Map();
  for (const [role, fallback] of Object.entries(ROLE_DEFAULTS)) {
    const prefix = 'BAGENT_' + role.toUpperCase();
    const url = endpoint(env[prefix + '_URL']);
    const model = (env[prefix + '_MODEL'] || fallback).trim();
    const authPrefix = role === 'decision' ? 'BAGENT_DECISION' : 'BAGENT_CLOUD';
    // 决策角色两种鉴权：默认走老网关（X-HW-APPKEY / X-HW-ID）；
    // 这两个字段为空时退回 API Key（Authorization: Bearer），模型名取 BAGENT_DECISION_MODEL。
    const apiKey = role === 'decision' ? (env.BAGENT_DECISION_APIKEY || '').trim() : '';
    const gatewayAppkey = (env[authPrefix + '_HW_APPKEY'] || '').trim();
    const gatewayId = (env[authPrefix + '_HW_ID'] || '').trim();
    const apiKeyMode = role === 'decision' && apiKey.length > 0 && !gatewayAppkey && !gatewayId;
    const headers = { 'Content-Type': 'application/json' };
    if (apiKeyMode) headers.Authorization = 'Bearer ' + apiKey;
    else {
      headers['X-HW-APPKEY'] = env[authPrefix + '_HW_APPKEY'];
      headers['X-HW-ID'] = env[authPrefix + '_HW_ID'];
    }
    if (role !== 'decision') headers.Authorization = env.BAGENT_CLOUD_AUTHORIZATION;
    const validHeaders = Object.values(headers).every(v => boundedText(v, 8192) && v.trim() && !/[\x00-\x1f\x7f]/.test(v));
    if (url && boundedText(model, 256) && validHeaders) configured.set(role, { url, model, headers });
  }
  return configured;
}

function protectedValues(env) {
  const keys = ['BAGENT_DECISION_URL', 'BAGENT_GROUNDING_URL', 'BAGENT_VERIFICATION_URL',
    'BAGENT_DECISION_HW_APPKEY', 'BAGENT_DECISION_HW_ID', 'BAGENT_DECISION_APIKEY', 'BAGENT_CLOUD_AUTHORIZATION', 'BAGENT_CLOUD_HW_APPKEY', 'BAGENT_CLOUD_HW_ID'];
  const values = new Set(keys.map(key => env[key]?.trim()).filter(Boolean));
  for (const key of keys.filter(key => key.endsWith('_URL'))) {
    const url = endpoint(env[key]);
    if (url) values.add(url);
  }
  for (const key of ['BAGENT_CLOUD_AUTHORIZATION', 'BAGENT_DECISION_APIKEY']) {
    const token = env[key]?.trim().replace(/^bearer\s+/i, '');
    if (token) values.add(token);
  }
  return [...values];
}

function checkOutputText(text, protectedList) {
  // Short fixture values such as "x" should not match an unrelated sentence.
  if (protectedList.some(value => value.length >= 8 ? text.includes(value) : text.trim() === value)) throw failure('provider_error');
  return text;
}

function anthropicToOpenAI(data) {
  const blocks = Array.isArray(data.content) ? data.content : [];
  const text = blocks.filter(block => block && block.type === 'text' && typeof block.text === 'string').map(block => block.text).join('');
  const reason = data.stop_reason;
  const finish_reason = reason === 'max_tokens' ? 'length' : (reason === 'refusal' || reason === 'content_filter') ? 'content_filter' : 'stop';
  return {
    choices: [{ finish_reason, message: { content: text } }],
    usage: { prompt_tokens: data.usage?.input_tokens, completion_tokens: data.usage?.output_tokens },
  };
}

function publicResponse(data, role, payload, protectedList) {
  if (data.error || data.error_type) throw failure('provider_error');
  // 兼容 Anthropic Messages 形状的回包（如 MaaS /v1/messages）：请求仍按 OpenAI 形状发，
  // 该网关接受 messages[].content 里的 image_url 图片块；只在回包侧做一次归一化。
  if (role !== 'verification' && !Array.isArray(data.choices) && (data.type === 'message' || Array.isArray(data.content))) {
    data = anthropicToOpenAI(data);
  }
  const usage = {};
  for (const key of ['prompt_tokens', 'input_tokens', 'completion_tokens', 'output_tokens', 'total_tokens']) {
    const count = data.usage?.[key];
    if (Number.isSafeInteger(count) && count >= 0) usage[key] = count;
  }
  if (role !== 'verification') {
    const choice = data.choices?.[0], message = choice?.message;
    if (choice?.finish_reason === 'length') throw failure('response_truncated');
    if (choice?.finish_reason === 'content_filter' || message?.refusal) throw failure('response_refused');
    if (!Array.isArray(data.choices) || choice?.finish_reason !== 'stop' || message?.tool_calls?.length || message?.function_call ||
        typeof message?.content !== 'string' || !message.content.trim()) throw failure('invalid_response');
    return { choices: [{ finish_reason: 'stop', message: { content: checkOutputText(message.content, protectedList) } }], usage };
  }

  // Only echo question IDs and choice labels that the extension itself supplied.
  // ModelService still verifies the probability range, sum and winning choice.
  if (!record(data.answers) || Object.keys(data.answers).length !== Object.keys(payload.questions).length) throw failure('invalid_response');
  const answers = Object.create(null);
  for (const [id, question] of Object.entries(payload.questions)) {
    const answer = data.answers[id], labels = Object.keys(question.criteria), probabilities = answer?.probabilities;
    if (!Object.hasOwn(data.answers, id) || answer?.error || answer?.error_type || answer?.type !== 'choice' ||
        !record(probabilities) || Object.keys(probabilities).length !== labels.length) throw failure('invalid_response');
    const publicProbabilities = Object.create(null);
    for (const label of labels) {
      if (!Object.hasOwn(probabilities, label) || !Number.isFinite(probabilities[label])) throw failure('invalid_response');
      publicProbabilities[checkOutputText(label, protectedList)] = probabilities[label];
    }
    const result = { type: 'choice', probabilities: publicProbabilities };
    if (answer.choice !== undefined) {
      if (typeof answer.choice !== 'string' || !Object.hasOwn(publicProbabilities, answer.choice)) throw failure('invalid_response');
      result.choice = answer.choice;
    }
    if (answer.confidence !== undefined) {
      if (!Number.isFinite(answer.confidence)) throw failure('invalid_response');
      result.confidence = answer.confidence;
    }
    answers[checkOutputText(id, protectedList)] = result;
  }
  return { answers, usage };
}

function validMessage(message) {
  if (!keysOnly(message, ['role', 'content']) || !['system', 'user', 'assistant'].includes(message.role)) return false;
  if (typeof message.content === 'string') return boundedText(message.content, 1024 * 1024);
  return Array.isArray(message.content) && message.content.length > 0 && message.content.length <= 32 && message.content.every(part =>
    (keysOnly(part, ['type', 'text']) && part.type === 'text' && boundedText(part.text, 1024 * 1024)) ||
    (keysOnly(part, ['type', 'image_url']) && part.type === 'image_url' && keysOnly(part.image_url, ['url']) && imageData(part.image_url.url)));
}

function upstreamBody(role, profile, payload) {
  if (role === 'verification') {
    if (!keysOnly(payload, ['state', 'images', 'questions']) || !boundedText(payload.state, 32000) ||
        !Array.isArray(payload.images) || payload.images.length > 3 || !payload.images.every(imageData) || !record(payload.questions)) throw failure('invalid_configuration');
    const questions = Object.values(payload.questions);
    if (!questions.length || questions.length > 16 || questions.some(q =>
      !keysOnly(q, ['type', 'instructions', 'criteria']) || q.type !== 'choice' || !boundedText(q.instructions, 4000) ||
      !record(q.criteria) || Object.keys(q.criteria).length < 2 || Object.keys(q.criteria).length > 17 ||
      !Object.values(q.criteria).every(v => boundedText(v, 2000)))) throw failure('invalid_configuration');
    return { model: profile.model, state: payload.state, images: payload.images, questions: payload.questions };
  }
  if (!keysOnly(payload, ['messages', 'max_tokens', 'temperature', 'stream']) || !Array.isArray(payload.messages) ||
      !payload.messages.length || payload.messages.length > 64 || !payload.messages.every(validMessage) ||
      !Number.isInteger(payload.max_tokens) || payload.max_tokens < 1 || payload.max_tokens > 16384 ||
      (payload.temperature !== undefined && (!Number.isFinite(payload.temperature) || payload.temperature < 0 || payload.temperature > 2)) ||
      (payload.stream !== undefined && payload.stream !== false)) throw failure('invalid_configuration');
  const body = { model: profile.model, messages: payload.messages, max_tokens: payload.max_tokens, temperature: payload.temperature ?? 0, stream: false };
  // Keep the existing provider's non-thinking contract, including UI-Venus.
  if (/glm/i.test(profile.model)) { body.thinking = { type: 'disabled' }; body.enable_thinking = false; }
  else if (/deepseek|kimi|qwen|venus/i.test(profile.model)) body.chat_template_kwargs = { enable_thinking: false };
  return body;
}

async function boundedResponse(response) {
  const reader = response.body?.getReader();
  if (!reader) throw failure('invalid_response');
  try {
    const chunks = [];
    let total = 0;
    if (Number(response.headers.get('content-length')) > MAX_RESPONSE_BYTES) throw failure('invalid_response');
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_RESPONSE_BYTES) throw failure('invalid_response');
      chunks.push(value);
    }
    let body;
    try { body = JSON.parse(Buffer.concat(chunks, total).toString('utf8')); } catch { throw failure('invalid_response'); }
    if (!record(body)) throw failure('invalid_response');
    return body;
  } catch (error) { void reader.cancel().catch(() => {}); throw error; }
  finally { reader.releaseLock(); }
}

export function createModelProxy(env = process.env, fetcher = globalThis.fetch) {
  const roles = loadRoles(env);
  const protectedList = protectedValues(env);
  let totalActive = 0;
  return {
    openSession({ trusted, send }) {
      const active = new Map();
      let ready = false;
      let closed = false;
      function reply(id, result) { if (!closed) send({ type: 'model.result', id, ...result }); }
      async function request(msg) {
        const { id, role, payload, timeoutMs = MAX_TIMEOUT_MS } = msg;
        if (!boundedText(id, 128) || active.has(id)) return;
        let entry;
        let timer;
        try {
          if (!ready || !roles.has(role)) throw failure('invalid_configuration');
          if (active.size >= 4 || totalActive >= 12) throw failure('transport_error');
          if (!keysOnly(msg, ['type', 'id', 'role', 'payload', 'timeoutMs']) || !Number.isFinite(timeoutMs) || timeoutMs <= 0) throw failure('invalid_configuration');
          const profile = roles.get(role);
          const body = upstreamBody(role, profile, payload);
          entry = { controller: new AbortController(), reason: 'cancelled' };
          active.set(id, entry);
          totalActive++;
          timer = setTimeout(() => { entry.reason = 'timeout'; entry.controller.abort(); }, Math.min(timeoutMs, MAX_TIMEOUT_MS));
          const response = await fetcher(profile.url, { method: 'POST', headers: profile.headers, body: JSON.stringify(body), redirect: 'error', signal: entry.controller.signal });
          if (!response.ok) { void response.body?.cancel().catch(() => {}); throw failure('http_status', response.status); }
          const data = publicResponse(await boundedResponse(response), role, payload, protectedList);
          if (entry.controller.signal.aborted) throw failure(entry.reason);
          reply(id, { ok: true, data });
        } catch (error) {
          let code = 'transport_error';
          if (entry?.controller.signal.aborted) code = entry.reason;
          else if (['invalid_configuration', 'http_status', 'invalid_response', 'provider_error', 'response_truncated', 'response_refused'].includes(error?.code)) code = error.code;
          reply(id, { ok: false, error: code === 'http_status' ? { code, status: error.status } : { code } });
        } finally {
          if (entry) { clearTimeout(timer); active.delete(id); totalActive--; }
        }
      }
      return {
        hello() {
          ready = trusted && roles.size > 0;
          send({ type: 'model.ready', version: 1, roles: ready ? [...roles.keys()] : [], ...(!ready && { code: trusted ? 'invalid_configuration' : 'untrusted_bridge' }) });
        },
        handle(msg) {
          if (msg.type === 'model.request') { void request(msg); return true; }
          if (msg.type === 'model.cancel') { active.get(msg.id)?.controller.abort(); return true; }
          return false;
        },
        close() { closed = true; for (const entry of active.values()) entry.controller.abort(); },
      };
    },
  };
}
