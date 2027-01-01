# Releasing

Releases are cut by pushing a version tag. `.github/workflows/release.yml` then builds and checks the
package and creates a GitHub Release whose notes are the version's CHANGELOG section, with the package
and the VS Code extension attached. Publishing to PyPI and pushing the Docker image to GitHub Container
Registry are switched off until you set the repository variables `PUBLISH_PYPI` and `PUBLISH_DOCKER`
to `true` (*Settings → Secrets and variables → Actions → Variables*), after the setup below.

## One-time setup

1. **GitHub repository.** Push this repository (github.com/A-Ghaderi/ensemble).
2. **PyPI trusted publishing** (no API token is stored anywhere). On pypi.org, go to *Your projects →
   Publishing → Add a new pending publisher*: project `ensemble-agents`, your GitHub owner and repository,
   workflow `release.yml`, environment `pypi`.
3. **GitHub environment.** In the repository, *Settings → Environments → New environment* `pypi`.
   Optionally require a reviewer, so every publish needs a click.
4. **Branch protection** on `main`: require the `ci` checks to pass.

5. **Claude Code plugin.** Nothing to set up: the marketplace is this repository
   (`.claude-plugin/marketplace.json`), so `/plugin install ensemble --marketplace A-Ghaderi/ensemble`
   works as soon as `main` is public. `plugins/ensemble-agents`, the skills-only edition, was made for
   Claude's plugin directory (claude.ai/directory/manage), which refused it, finally on 2027-01-01:
   without Verified status a plugin may not have Claude run a tool it doesn't include, nor change
   settings or the git setup in ways that last. Its setup runs `ensemble up --no-mcp`. After changing a
   skill, run `python scripts/directory_plugin.py` (a unit test checks it).

6. **VS Code extension (optional).** Every release attaches `ensemble-vscode-x.y.z.vsix` to the GitHub
   Release. To also publish it to the stores: create a publisher at
   https://marketplace.visualstudio.com/manage (its id goes in `editors/vscode/package.json` as
   `publisher`), make a personal access token with *Marketplace: Manage*, and store it as the repository
   secret `VSCE_PAT`. For Open VSX (used by VSCodium, Cursor and Windsurf), sign in at open-vsx.org,
   create the same namespace, and store a token as `OVSX_PAT`. Without these secrets the store step is
   skipped.

The Docker image needs no setup: the workflow pushes it to `ghcr.io/<owner>/<repo>` with the built-in
token. Make the package public under *Packages* if others should be able to pull it.

## Branches

Daily work goes to `dev`; CI runs there on every push. `main` changes only for a release: Claude's plugin
directory and the plugin marketplace read it, and `install.sh` is fetched from it. To try `dev`:

```bash
curl -fsSL https://raw.githubusercontent.com/A-Ghaderi/ensemble/dev/install.sh |
  ENSEMBLE_SOURCE=git+https://github.com/A-Ghaderi/ensemble@dev sh
```

`ensemble update` then keeps following `dev`; run the normal install line to return to releases.

## Cutting a release

1. Bump `__version__` in `src/ensemble/__init__.py`, and `version` in `editors/vscode/package.json` and
   `plugins/ensemble/.claude-plugin/plugin.json` to match (the workflow and the unit tests check).
   Claude Code updates installed plugins only when this version changes.
2. Move the `Unreleased` entries in `CHANGELOG.md` into a new `## [x.y.z] - YYYY-MM-DD` section.
3. Check locally: `make check`, `make eval`, and `python -m build && twine check --strict dist/*`.
   The unit tests also check the version in the install lines of the READMEs and `docs/DEPLOYMENT.md`.
4. Commit on `dev`, merge it into `main`, then tag and push: `git tag vx.y.z && git push origin main vx.y.z`. The plugins get tags of
   their own on the same commit, `claude-code-plugin-vx.y.z` and `codex-plugin-vx.y.z` (they start no
   workflow).

The workflow refuses a tag that doesn't match `__version__`, or a version without a CHANGELOG section.

After the **first** release reaches PyPI, make it the default source of the one-line install: in
`install.sh`, change `SOURCE="${ENSEMBLE_SOURCE:-github}"` to `pypi`, and in the README replace the
`git+https://…` install lines with `uv tool install "ensemble-agents[server,mcp]"`. Until then,
the script and `ensemble update` install the highest `vx.y.z` tag, so a release reaches users when its
tag is pushed, and nothing on `main` does before that.
