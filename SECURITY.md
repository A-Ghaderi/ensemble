# Security policy

Ensemble carries text between coding agents, holds tokens and runs hooks inside developers'
checkouts, so we treat security reports as the top priority.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead:
[Report a vulnerability](https://github.com/A-Ghaderi/ensemble/security/advisories/new).
Include what an attacker needs (a project member? network access to the server? nothing?), what they
gain, and steps to reproduce. We aim to acknowledge within 3 working days.

## Scope

In scope:

- a teammate's text (messages, decisions, intent titles, focus) making another member's agent act
  against its user's instructions, or escaping Ensemble's quoting;
- secrets leaving a developer's machine despite redaction;
- authentication or authorization bypass on the server, including revoked tokens still working;
- hooks or the daemon running code, or reading or writing files outside the checkout.

Known limits are documented, not vulnerabilities: the injection detector is a heuristic with
measured recall (docs/EVALS.md), and anyone holding a valid join code can join a project until the
code is rotated (`ensemble join-code`).

What Ensemble defends against, how, and the evidence for each defense are in
[docs/THREAT_MODEL.md](docs/THREAT_MODEL.md), together with the risks it accepts.

## Supported versions

Only the latest release receives fixes while Ensemble is below 1.0.
