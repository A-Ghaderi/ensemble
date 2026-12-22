// Ensemble for VS Code: the team in a panel and the status bar, messages a person can answer, approval
// of agents' changes to shared interfaces, a daily digest, and a warning before you edit a file a
// teammate is working on. Plain JavaScript, no dependencies: it runs the `ensemble` CLI. The logic that
// can be tested without VS Code lives in model.js.
'use strict';

const vscode = require('vscode');
const { execFile } = require('child_process');
const path = require('path');
const model = require('./model');

const TIMEOUT_MS = 15000;

/** @type {vscode.StatusBarItem} */
let teamItem;
/** @type {vscode.StatusBarItem} */
let fileItem;
/** @type {vscode.TreeView<any>} */
let treeView;
/** @type {any} */
let lastPanel = null;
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

/** Run `ensemble <args>` (an argument list: never a shell); resolves to {code, stdout, stderr}. */
async function run(args) {
  const cwd = root();
  if (!cwd) return { code: -1, stdout: '', stderr: 'no folder open' };
  const [program, ...prefix] = await ensembleCommand(cwd);
  return new Promise((resolve) => {
    execFile(program, [...prefix, ...args], { cwd, timeout: TIMEOUT_MS }, (error, stdout, stderr) => {
      const code = error ? (typeof error.code === 'number' ? error.code : -1) : 0;
      resolve({ code, stdout: stdout || '', stderr: stderr || '' });
    });
  });
}

/** Run a `--json` command (built by model.jsonArgs); the parsed output, or null. */
async function runJson(args) {
  const done = await run(args);
  try {
    return JSON.parse(done.stdout);
  } catch (e) {
    return null;
  }
}

function relative(uri) {
  const base = root();
  if (!base || uri.scheme !== 'file') return null;
  const rel = path.relative(base, uri.fsPath);
  return rel.startsWith('..') || path.isAbsolute(rel) ? null : rel.split(path.sep).join('/');
}

// --------------------------------------------------------------------------- the panel

class PanelTree {
  constructor() {
    this.emitter = new vscode.EventEmitter();
    this.onDidChangeTreeData = this.emitter.event;
    this.nodes = [];
  }

  update(panel) {
    this.nodes = model.panelTree(panel);
    this.emitter.fire(undefined);
  }

  getChildren(element) {
    return element ? element.children : this.nodes;
  }

  getTreeItem(n) {
    const state = n.children.length
      ? n.expanded
        ? vscode.TreeItemCollapsibleState.Expanded
        : vscode.TreeItemCollapsibleState.Collapsed
      : vscode.TreeItemCollapsibleState.None;
    const item = new vscode.TreeItem(n.label, state);
    item.id = n.id;
    if (n.description) item.description = n.description;
    if (n.tooltip) item.tooltip = n.tooltip; // a plain string: never rendered as Markdown
    if (n.icon) item.iconPath = new vscode.ThemeIcon(n.icon);
    if (n.contextValue) item.contextValue = n.contextValue;
    return item;
  }
}

const tree = new PanelTree();

async function refresh() {
  const panel = await runJson(model.jsonArgs('panel'));
  const fresh = model.newApprovals(lastPanel, panel);
  lastPanel = panel;
  tree.update(panel || { online: false, error: 'Ensemble did not answer. Run `ensemble doctor` in a terminal.' });
  const count = model.badgeCount(panel);
  treeView.badge = count ? { value: count, tooltip: `${count} waiting for you` } : undefined;
  updateTeamItem(panel);
  if (fresh.length && panel && panel.approvals && panel.approvals.required) {
    const what = fresh.length === 1 ? `the interface of ${fresh[0].symbol}` : `${fresh.length} interfaces`;
    vscode.window
      .showInformationMessage(`Ensemble: your agent changed ${what}, which other files use. Review it?`, 'Review')
      .then((choice) => choice && vscode.commands.executeCommand('ensemble.panel.focus'));
  }
}

function updateTeamItem(panel) {
  if (!panel || !panel.online) {
    teamItem.text = '$(organization) Ensemble: offline';
    teamItem.tooltip = 'Ensemble is not set up here, or its server is down. Run `ensemble doctor` in a terminal.';
    teamItem.show();
    return;
  }
  const sessions = panel.team || [];
  const active = sessions.filter((s) => s.status === 'active').length;
  const waiting = model.badgeCount(panel);
  teamItem.text = `$(organization) ${active} active` + (waiting ? ` · ${waiting} for you` : '');
  teamItem.tooltip = sessions.length
    ? sessions.map((s) => `${s.member} (${s.agent}, ${s.status})${s.focus ? ': ' + model.short(s.focus, 80) : ''}`).join('\n')
    : 'Nobody is working right now';
  teamItem.show();
}

/** Run a command the person chose; say what went wrong in their words, else refresh. */
async function act(args, success) {
  const done = await run(args);
  if (done.code === 0) {
    if (success) vscode.window.showInformationMessage(`Ensemble: ${success}`);
  } else {
    const text = model.short((done.stderr || done.stdout).trim().split('\n').pop() || 'it failed', 300);
    vscode.window.showErrorMessage(`Ensemble: ${text}`);
  }
  await refresh();
}

async function reply(n) {
  if (!n || !n.member) return;
  const text = await vscode.window.showInputBox({
    title: `Message ${n.member}`,
    prompt: `${n.member}'s agents see this as a message from you`,
    validateInput: (value) => (value.length > 2000 ? 'At most 2000 characters' : null),
  });
  if (!text || !text.trim()) return;
  await act(model.replyArgs(n.member, text), `sent to ${n.member}`);
}

async function dismiss(n) {
  if (!n || !n.noteId) return;
  await act(model.dismissArgs([n.noteId]));
}

async function approve(n) {
  const pending = ((lastPanel && lastPanel.approvals && lastPanel.approvals.changes) || []).filter((c) => !c.approved);
  const ids = n && n.changeIds ? n.changeIds : pending.map((c) => c.id);
  const changes = pending.filter((c) => ids.includes(c.id));
  if (!changes.length) return;
  const choice = await vscode.window.showWarningMessage(
    changes.length === 1 ? 'Approve this interface change?' : `Approve these ${changes.length} interface changes?`,
    { modal: true, detail: model.approvalDetail(changes) + '\n\nTeammates whose code uses these are told when it lands.' },
    'Approve',
  );
  if (choice !== 'Approve') return;
  await act(model.approveArgs(changes.map((c) => c.id)), 'approved: `ensemble land` can push it now');
}

async function showDigest() {
  const done = await run(['digest']);
  const content = done.code === 0 ? done.stdout : `Ensemble could not make the digest:\n\n${done.stderr || done.stdout}`;
  // plain text: nothing in it is rendered, followed or run
  const doc = await vscode.workspace.openTextDocument({ language: 'plaintext', content });
  await vscode.window.showTextDocument(doc, { preview: true });
}

// --------------------------------------------------------------------------- the open file

async function checkFile(editor) {
  const rel = editor ? relative(editor.document.uri) : null;
  if (!rel) {
    fileItem.hide();
    return;
  }
  const result = await runJson(model.checkArgs(rel));
  const verdict = result && result.results ? result.results[rel] : null;
  checked.set(rel, verdict);
  if (!verdict || verdict.decision === 'allow') {
    fileItem.hide();
    return;
  }
  const who = [...new Set((verdict.conflicts || []).map((c) => c.member).filter(Boolean))].join(', ');
  const blocked = verdict.decision === 'deny';
  fileItem.text = blocked ? `$(lock) Claimed by ${model.short(who, 60)}` : `$(warning) ${model.short(who, 60)} working here`;
  fileItem.tooltip = (verdict.conflicts || []).map((c) => model.short(c.message, 300)).join('\n');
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
  const text = first ? model.short(first.message, 300) : 'A teammate is working on this file.';
  const show = verdict.decision === 'deny' ? vscode.window.showErrorMessage : vscode.window.showWarningMessage;
  show(`Ensemble: ${text}`, 'Show team').then((choice) => {
    if (choice) vscode.commands.executeCommand('ensemble.panel.focus');
  });
}

async function openDashboard() {
  await run(['dashboard']);
}

function schedule() {
  if (timer) clearInterval(timer);
  const seconds = Math.max(5, vscode.workspace.getConfiguration('ensemble').get('refreshSeconds') || 30);
  timer = setInterval(() => {
    refresh();
    checkFile(vscode.window.activeTextEditor);
  }, seconds * 1000);
}

function activate(context) {
  teamItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
  teamItem.command = 'ensemble.panel.focus';
  fileItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 49);
  fileItem.command = 'ensemble.panel.focus';
  treeView = vscode.window.createTreeView('ensemble.panel', { treeDataProvider: tree, showCollapseAll: true });
  context.subscriptions.push(
    teamItem,
    fileItem,
    treeView,
    vscode.commands.registerCommand('ensemble.showTeam', () => vscode.commands.executeCommand('ensemble.panel.focus')),
    vscode.commands.registerCommand('ensemble.openDashboard', openDashboard),
    vscode.commands.registerCommand('ensemble.refresh', () => {
      refresh();
      checkFile(vscode.window.activeTextEditor);
    }),
    vscode.commands.registerCommand('ensemble.reply', reply),
    vscode.commands.registerCommand('ensemble.dismiss', dismiss),
    vscode.commands.registerCommand('ensemble.approve', approve),
    vscode.commands.registerCommand('ensemble.digest', showDigest),
    vscode.window.onDidChangeActiveTextEditor(checkFile),
    vscode.workspace.onDidChangeTextDocument(onEdit),
    vscode.workspace.onDidChangeConfiguration((e) => {
      if (e.affectsConfiguration('ensemble')) schedule();
    }),
    { dispose: () => timer && clearInterval(timer) },
  );
  refresh();
  checkFile(vscode.window.activeTextEditor);
  schedule();
}

function deactivate() {}

module.exports = { activate, deactivate };
