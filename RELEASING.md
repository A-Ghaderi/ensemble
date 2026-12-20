# Releasing

Releases are cut by pushing a version tag. `.github/workflows/release.yml` then builds and checks the
package, publishes it to PyPI, pushes the Docker image to GitHub Container Registry, and creates a
GitHub Release whose notes are the version's CHANGELOG section.

## One-time setup

1. **GitHub repository.** Push this repository (github.com/A-Ghaderi/ensemble).
2. **PyPI trusted publishing** (no API token is stored anywhere). On pypi.org, go to *Your projects →
   Publishing → Add a new pending publisher*: project `ensemble-agents`, your GitHub owner and repository,
   workflow `release.yml`, environment `pypi`.
3. **GitHub environment.** In the repository, *Settings → Environments → New environment* `pypi`.
   Optionally require a reviewer, so every publish needs a click.
4. **Branch protection** on `main`: require the `ci` checks to pass.

The Docker image needs no setup: the workflow pushes it to `ghcr.io/<owner>/<repo>` with the built-in
token. Make the package public under *Packages* if others should be able to pull it.

## Cutting a release

1. Bump `__version__` in `src/ensemble/__init__.py` (the only place the version lives).
2. Move the `Unreleased` entries in `CHANGELOG.md` into a new `## [x.y.z] - YYYY-MM-DD` section.
3. Check locally: `make check`, `make eval`, and `python -m build && twine check --strict dist/*`.
4. Commit, then tag and push: `git tag vx.y.z && git push origin main vx.y.z`.

The workflow refuses a tag that doesn't match `__version__`, or a version without a CHANGELOG section.

After the **first** release reaches PyPI, make it the default source of the one-line install: in
`install.sh`, change `SOURCE="${ENSEMBLE_SOURCE:-github}"` to `pypi`, and in the README replace the
`git+https://…` install lines with `uv tool install "ensemble-agents[server,mcp]"`. Until then, both
install straight from this repository's `main` branch.
