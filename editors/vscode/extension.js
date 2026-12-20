// Ensemble for VS Code: the team in the status bar, and a warning before you edit a file a teammate
// (person or coding agent) is working on. Plain JavaScript, no dependencies: it runs the `ensemble` CLI.
'use strict';

const vscode = require('vscode');
const { execFile } = require('child_process');
const path = require('path');

const TIMEOUT_MS = 10000;

/** @type {vscode.StatusBarItem} */
let teamItem;
/** @type {vscode.StatusBarItem} */
let fileItem;
/** @type {any} */
let lastStatus = null;
/** @type {Map<string, any>} */
const checked = new Map();
let timer = null;

function root() {
  const folder = vscode.workspace.workspaceFolders && vscode.workspace.workspaceFolders[0];
  return folder ? folder.uri.fsPath : null;
}

/** The command line that runs Ensemble here: [program, ...prefix args]. */
function ensembleCommand(cwd) {
  const configured = vscode.workspace.getConfiguration('ensemble').get('command');
  if (configured) return Promise.resolve([configured]);
  return new Promise((resolve) => {
    execFile('git', ['config', '--get', 'ensemble.python'], { cwd, timeout: TIMEOUT_MS }, (error, stdout) => {
      const python = (stdout || '').trim();
      resolve(!error && python ? [python, '-m', 'ensemble'] : ['ensemble']);
    });
  });
}

/** Run `ensemble <args> --json`; resolves to the parsed output, or null (Ensemble not set up, server down…). */
async function ensemble(args) {
  const cwd = root();
  if (!cwd) return null;
  const [program, ...prefix] = await ensembleCommand(cwd);
  return new Promise((resolve) => {
    execFile(program, [...prefix, ...args, '--json'], { cwd, timeout: TIMEOUT_MS }, (error, stdout) => {
      try {
        resolve(JSON.parse(stdout));
      } catch (e) {
        resolve(null);
      }
    });
  });
}

function relative(uri) {
  const base = root();
  if (!base || uri.scheme !== 'file') return null;
  const rel = path.relative(base, uri.fsPath);
  return rel.startsWith('..') || path.isAbsolute(rel) ? null : rel.split(path.sep).join('/');
}

async function refreshTeam() {
  const status = await ensemble(['status']);
  lastStatus = status;
  if (!status) {
    teamItem.text = '$(organization) Ensemble: offline';
    teamItem.tooltip = 'Ensemble is not set up here, or its server is down. Run `ensemble doctor` in a terminal.';
    teamItem.show();
    return;
  }
  const sessions = (status.sessions || []).filter((s) => s.status !== 'ended');
  const active = sessions.filter((s) => s.status === 'active').length;
  const intents = (status.intents || []).length;
  teamItem.text = `$(organization) ${active} active · ${intents} in progress`;
  teamItem.tooltip = sessions.length
    ? sessions.map((s) => `${s.member_name} (${s.agent}, ${s.status})${s.focus ? ': ' + s.focus.slice(0, 80) : ''}`).join('\n')
    : 'Nobody is working right now';
  teamItem.show();
}

async function checkFile(editor) {
  const rel = editor ? relative(editor.document.uri) : null;
  if (!rel) {
    fileItem.hide();
    return;
  }
  const result = await ensemble(['check', rel]);
  const verdict = result && result.results ? result.results[rel] : null;
  checked.set(rel, verdict);
  if (!verdict || verdict.decision === 'allow') {
    fileItem.hide();
    return;
  }
  const who = [...new Set((verdict.conflicts || []).map((c) => c.member).filter(Boolean))].join(', ');
  const blocked = verdict.decision === 'deny';
  fileItem.text = blocked ? `$(lock) Claimed by ${who}` : `$(warning) ${who} working here`;
  fileItem.tooltip = (verdict.conflicts || []).map((c) => c.message).join('\n');
  fileItem.backgroundColor = new vscode.ThemeColor(blocked ? 'statusBarItem.errorBackground' : 'statusBarItem.warningBackground');
  fileItem.show();
}

/** Warn once per file when you start typing in a file someone else is working on. */
const warned = new Set();
function onEdit(event) {
  const rel = relative(event.document.uri);
  const verdict = rel ? checked.get(rel) : null;
  if (!verdict || verdict.decision === 'allow' || warned.has(rel)) return;
  warned.add(rel);
  const first = (verdict.conflicts || [])[0];
  const text = first ? first.message : 'A teammate is working on this file.';
  const show = verdict.decision === 'deny' ? vscode.window.showErrorMessage : vscode.window.showWarningMessage;
  show(`Ensemble: ${text}`, 'Show team').then((choice) => {
    if (choice) vscode.commands.executeCommand('ensemble.showTeam');
  });
}

async function showTeam() {
  const status = lastStatus || (await ensemble(['status']));
  if (!status) {
    vscode.window.showWarningMessage('Ensemble: no team status (run `ensemble doctor` in a terminal).');
    return;
  }
  const items = [];
  for (const s of (status.sessions || []).filter((x) => x.status !== 'ended')) {
    items.push({ label: `$(person) ${s.member_name}`, description: `${s.agent} · ${s.status}`, detail: s.focus || '' });
  }
  for (const i of status.intents || []) {
    items.push({
      label: `$(target) ${i.title}`,
      description: `${i.member_name}${i.implicit ? ' · inferred' : ''}`,
      detail: (i.scope || []).slice(0, 5).join(', '),
    });
  }
  for (const c of (status.claims || []).filter((x) => x.mode === 'exclusive')) {
    items.push({ label: `$(lock) ${c.pattern}`, description: c.member_name, detail: c.reason || '' });
  }
  vscode.window.showQuickPick(items.length ? items : [{ label: 'Nobody is working right now' }], {
    title: 'Ensemble: team',
    matchOnDescription: true,
    matchOnDetail: true,
  });
}

async function openDashboard() {
  const cwd = root();
  if (!cwd) return;
  const [program, ...prefix] = await ensembleCommand(cwd);
  execFile(program, [...prefix, 'dashboard'], { cwd, timeout: TIMEOUT_MS });
}

function schedule() {
  if (timer) clearInterval(timer);
  const seconds = Math.max(5, vscode.workspace.getConfiguration('ensemble').get('refreshSeconds') || 30);
  timer = setInterval(() => {
    refreshTeam();
    checkFile(vscode.window.activeTextEditor);
  }, seconds * 1000);
}

function activate(context) {
  teamItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  teamItem.command = 'ensemble.showTeam';
  fileItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 49);
  fileItem.command = 'ensemble.showTeam';
  context.subscriptions.push(
    teamItem,
    fileItem,
    vscode.commands.registerCommand('ensemble.showTeam', showTeam),
    vscode.commands.registerCommand('ensemble.openDashboard', openDashboard),
    vscode.commands.registerCommand('ensemble.refresh', () => {
      refreshTeam();
      checkFile(vscode.window.activeTextEditor);
    }),
    vscode.window.onDidChangeActiveTextEditor(checkFile),
    vscode.workspace.onDidChangeTextDocument(onEdit),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration('ensemble')) schedule();
    }),
    { dispose: () => timer && clearInterval(timer) },
  );
  refreshTeam();
  checkFile(vscode.window.activeTextEditor);
  schedule();
}

function deactivate() {}

module.exports = { activate, deactivate };
