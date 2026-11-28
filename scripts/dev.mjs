/**
 * Dev runner: starts the FastAPI backend on :8000 and Vite on :3000, and stops both on exit.
 * The Vite dev server proxies /api to the backend, so the browser only ever talks to :3000.
 */
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const backend = join(root, 'backend');
const python = process.env.PYTHON ?? 'python3';
const children = [];
let shuttingDown = false;

function run(name, command, args, cwd) {
  const child = spawn(command, args, { cwd, stdio: 'inherit', env: process.env });
  child.on('exit', (code) => {
    if (!shuttingDown) {
      console.error(`[dev] ${name} exited with code ${code}`);
      shutdown(code ?? 1);
    }
  });
  children.push(child);
  return child;
}

function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  for (const child of children) {
    if (!child.killed) child.kill('SIGTERM');
  }
  process.exit(code);
}

process.on('SIGINT', () => shutdown(0));
process.on('SIGTERM', () => shutdown(0));

if (existsSync(join(backend, 'app', 'main.py'))) {
  run('api', python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000'], backend);
} else {
  console.warn('[dev] backend/app/main.py not found; starting the web app only');
}

run('web', join(root, 'node_modules', '.bin', 'vite'), ['--port', '3000'], root);
