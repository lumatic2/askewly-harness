# Changelog

Each release is a snapshot of how the harness is actually run at that date.

## 0.2.0 — 2026-12-24

- Plans now record which project goal a milestone advances. Work can resume from an approval receipt after a session change.
- At the end of a run, `reverify_steps.py` rechecks eligible step commands and lists skipped checks for review. Completion uses this evidence instead of running the same suite twice.
- Plan validation and resume now use the validator shipped with the plugin, including when no standalone skills are installed.
- Session handoffs preserve dated reminders. Commands in a handoff require an explicit `--run-waits` after review. The documented commit step stays local.
- The five skill names are unchanged. No host hooks or external session launchers are installed.

## 0.1.4 — 2026-11-20

- Taking over work from another session (`harness_work_state.py resume`) no longer fails on a module that is not part of this distribution. Found while running the full flow on Codex.

## 0.1.3 — 2026-11-20

- README gives the Claude Code update as the two commands that were actually exercised (`/plugin marketplace update` then `/plugin update`).
- `session-end` no longer carries a comment describing the old copy-install layout.

## 0.1.2 — 2026-11-20

- On Codex, skills pick the newest installed plugin version by version order and say so when the plugin cannot be found, instead of failing later on a missing script path.
- `skills/` re-taken from the source at the commit recorded in `skills/MANIFEST.md` (completion-gate fixes).

## 0.1.1 — 2026-11-20

- README lists where the install was actually exercised. No change to the skills.

## 0.1.0 — 2026-11-20

First plugin release.

- Installs as a plugin on Claude Code and Codex (`askewly@askewly`). The `install.sh` / `install.ps1` copy installers are removed.
- Skills are called with the plugin name in front: `/askewly:harness-plan`, `/askewly:harness-run`, `/askewly:harness-done`, `/askewly:harness-bootstrap`, `/askewly:session-end`.
- Skill bodies no longer assume a fixed copy-install folder; they resolve the plugin's install location at run time.
- `skills/` re-taken from the source at `e6131d3` (see `skills/MANIFEST.md`).
