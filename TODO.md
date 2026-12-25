### 🔎 [REVIEW] F56: Run CI on ubuntu-latest only

> - **Note:** CI test job runs on ubuntu-latest only

- Bump: `PATCH`
- Affected files/symbols: `.github/workflows/ci.yml` (`jobs.test.strategy.matrix.os`, `jobs.test.runs-on`), `AGENTS.md` / `README.md` only if they state macOS CI coverage.
- Problem: the `test` job runs on `[ubuntu-latest, macos-latest]`. macOS arm64 runners are frequently not acquired (job waits 15 minutes and fails with "The job was not acquired by Runner"), and a failure on either OS cancels the other and skips the tag-gated `release` job, so releases are blocked by runner capacity rather than by code.
- Change: run the `test` job on `ubuntu-latest` only (drop the matrix or reduce it to the single Linux entry). The tag-versus-`VERSION` check and the `release` job stay unchanged.
- Acceptance criteria:
  - `.github/workflows/ci.yml` contains no `macos-*` runner; the `release` job still has `needs: test` and the `refs/tags/v*` condition.
  - No documentation claims macOS CI coverage.
  - Local verification commands of the project pass.
