// The Ensemble panel's logic, without VS Code: what the tree shows for `ensemble panel --json`, and the
// exact command lines the panel runs. Plain JavaScript with no requires, so tests run it under any engine.
//
// Safety: everything here is shown through VS Code's own tree and dialogs as plain text (no HTML, no
// Markdown, no links), and every command line is an argument list for execFile (no shell). Values a
// teammate controls are placed after `--`, so they can never be read as options.
'use strict';

const MEMBER = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,38}$/;
const ID = /^[0-9a-f]{12}$/;
const MAX_REPLY = 2000;
const MAX_LABEL = 120;

/** One line, at most n characters (the CLI already cleaned it: this only keeps the tree tidy). */
function short(text, n) {
  const line = String(text == null ? '' : text).replace(/\s+/g, ' ').trim();
  return line.length <= n ? line : line.slice(0, n - 1) + '…';
}

/** `ensemble <command> --json <rest>`: the flag goes before `--`, after which nothing is an option. */
function jsonArgs(command, rest) {
  return [command, '--json', ...(rest || [])];
}

function replyArgs(member, text) {
  if (!MEMBER.test(String(member || ''))) throw new Error('not a member name: ' + member);
  const body = String(text || '').trim();
  if (!body) throw new Error('empty reply');
  if (body.length > MAX_REPLY) throw new Error('reply longer than ' + MAX_REPLY + ' characters');
  return ['msg', '--', member, body];
}

function dismissArgs(ids) {
  const clean = (ids || []).map(Number).filter((n) => Number.isInteger(n) && n > 0);
  if (!clean.length) throw new Error('nothing to dismiss');
  return ['inbox', '--dismiss', ...clean.map(String)];
}

function approveArgs(ids) {
  const clean = (ids || []).filter((id) => ID.test(String(id)));
  if (!clean.length || clean.length !== (ids || []).length) throw new Error('not change ids: ' + ids);
  return ['approve', '--yes', '--', ...clean];
}

function checkArgs(path) {
  return jsonArgs('check', ['--', String(path)]);
}

/** What the confirmation dialog says before a person approves interface changes. */
function approvalDetail(changes) {
  return changes
    .map((c) => {
      const after = c.after == null ? '(removed)' : c.after;
      const used = (c.used_in || []).slice(0, 3).join(', ');
      return `${c.path}\n  before: ${c.before}\n  after:  ${after}\n  used in: ${used}`;
    })
    .join('\n\n');
}

function node(id, label, extra) {
  return Object.assign({ id, label: short(label, MAX_LABEL), children: [] }, extra || {});
}

/** The tree for one `ensemble panel --json` answer: sections, each with its items. */
function panelTree(panel) {
  const p = panel || {};
  const sections = [];

  const pending = ((p.approvals && p.approvals.changes) || []).filter((c) => !c.approved);
  if (pending.length) {
    const required = !!(p.approvals && p.approvals.required);
    sections.push(
      node('approvals', `Approve interface changes (${pending.length})`, {
        icon: 'shield',
        expanded: true,
        description: required ? 'land waits for you' : 'optional here',
        contextValue: 'approvals',
        changeIds: pending.map((c) => c.id),
        children: pending.map((c) =>
          node('change:' + c.id, `${c.symbol} in ${c.path}`, {
            icon: c.kind === 'removed' ? 'trash' : 'symbol-method',
            description: c.kind === 'removed' ? 'removed' : 'changed',
            tooltip: approvalDetail([c]),
            contextValue: 'change',
            changeIds: [c.id],
          }),
        ),
      }),
    );
  }

  const inbox = p.inbox || [];
  sections.push(
    node('inbox', `For you (${inbox.length})`, {
      icon: 'mail',
      expanded: inbox.length > 0,
      children: inbox.map((n) => {
        const canReply = !!n.from && MEMBER.test(n.from);
        return node('note:' + n.id, n.title, {
          icon: n.kind === 'message' ? 'comment' : n.severity === 'high' || n.severity === 'block' ? 'warning' : 'info',
          description: n.when,
          tooltip: [n.title, n.body, n.path ? 'File: ' + n.path : ''].filter(Boolean).join('\n\n'),
          contextValue: canReply ? 'note-reply' : 'note',
          noteId: n.id,
          member: canReply ? n.from : null,
        });
      }),
    }),
  );

  const team = p.team || [];
  sections.push(
    node('team', `Team (${team.length} session${team.length === 1 ? '' : 's'})`, {
      icon: 'organization',
      expanded: true,
      description: p.online === false ? 'offline' : p.project || '',
      children: team.map((s) =>
        node('session:' + s.id, s.mine ? `${s.member} (you)` : s.member, {
          icon: s.status === 'active' ? 'pulse' : 'circle-outline',
          description: [s.agent, s.status, s.seen].filter(Boolean).join(' · '),
          tooltip: [s.focus, s.branch ? 'Branch: ' + s.branch : '', ...(s.intents || []).map((t) => 'Working on: ' + t)]
            .filter(Boolean)
            .join('\n'),
          contextValue: !s.mine && MEMBER.test(s.member) ? 'session-reply' : 'session',
          member: !s.mine && MEMBER.test(s.member) ? s.member : null,
          children: (s.intents || []).map((t, i) => node(`session:${s.id}:${i}`, t, { icon: 'target' })),
        }),
      ),
    }),
  );
  if (p.online === false && p.error) {
    sections.push(node('offline', 'Ensemble is offline', { icon: 'debug-disconnect', tooltip: p.error }));
  }
  return sections;
}

/** Approvals not seen in the previous answer: the panel tells the person about these once. */
function newApprovals(previous, current) {
  const seen = new Set((((previous || {}).approvals || {}).changes || []).map((c) => c.id));
  return (((current || {}).approvals || {}).changes || []).filter((c) => !c.approved && !seen.has(c.id));
}

/** The badge on the panel: what waits for the person. */
function badgeCount(panel) {
  const p = panel || {};
  const pending = ((p.approvals && p.approvals.changes) || []).filter((c) => !c.approved).length;
  const messages = (p.inbox || []).filter((n) => n.kind === 'message').length;
  return pending + messages;
}

const api = { short, jsonArgs, replyArgs, dismissArgs, approveArgs, checkArgs, approvalDetail, panelTree, newApprovals, badgeCount };
if (typeof module !== 'undefined') module.exports = api;
