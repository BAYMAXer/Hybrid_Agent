// run-e2e.mjs — 从 JSON 文件读参数跑 E2E（避开 shell 引号拆分）
import { readFileSync } from 'node:fs';
import { spawn } from 'node:child_process';
const cfg = JSON.parse(readFileSync(new URL('./e2e-task.json', import.meta.url), 'utf8'));
const child = spawn(process.execPath, [new URL('./reload-and-run.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'), cfg.instruction, cfg.url, cfg.scope], { stdio: 'inherit' });
child.on('exit', c => process.exit(c || 0));
