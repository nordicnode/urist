# PROOF — fort-watch lineage anchor stale (survival-critical)

Branch: `track/fort-watch-lineage-anchor` from main `3085563`.
Worktree: `~/workspace/df-agent-harness-worktrees/fort-watch-lineage-anchor`.

## Defect (live-observed 2026-12-14)

Live pointer `~/.config/df-agent-harness-scratch-s2/live-save.json`:
`{"save": "gen2-region6-01050-0-01052-11-06", "source":
"daemon-quicksave", "date": [1052, 11, 6]}`; base folder
`gen2-region6-01050-01-15` on disk with dated backups
`gen2-region6-01050-0-*`. But every hardcoded lineage anchor
still named the retired Mörulethad base
`gen2-region7-00332-01-15`: `urist-fort-watch.service --save`,
`urist-df-main.service --fallback-save`,
`scripts/install-supervisor.sh` `FALLBACK_SAVE`,
`scripts/prune_backups.py` `DEFAULT_SAVE`,
`urist-prune-backups.service --save`, pinned by
`tests/test_supervisor_s2.py`. A live crash restore searches
the anchor's lineage for dated backups — region7 has none in
the live save dir, so the restore would find no backup.
Same stale-pin class as the 2026-12-11 folder pin, one level
down: the folder followed the pointer, the anchor did not.

## Fix (general: derive, never pin)

`save_pointer.derive_lineage_anchor(save_dir, save, pinned=None)`:
a dated-backup pointer names its base by the backup-stem rule
(stem = base name, or its first 20 chars); the unique on-disk
base folder matching that stem is the anchor. Base-folder
pointer = its own anchor. Crash-evidence asides
(`-dead`/`-crash`/`-damaged`) are never candidates. Two bases
sharing a truncated stem = ambiguous: raises unless an
explicit pin disambiguates — never a guess. Base gone =
loaded folder itself is the anchor (restore into it).

Consumers:
- `resolve_live_save`: lag-advance checks the pointer's OWN
  derived lineage (ambiguous lineage skips advance loudly,
  pointer still loads); missing pointer + no explicit
  fallback REFUSES naming `install-supervisor.sh --save`
  (bootstrap writes the pointer everyone derives from).
  `check_manual_save`: rollback check against the requested
  save's own lineage.
- `fort_watch`: `--save` optional; without it the anchor
  derives from the pointer at startup (no pointer = exit 2,
  systemd retries) and `refresh_lineage_anchor` re-derives
  every poll/status/reset, so a fort change is followed
  without a unit edit. Explicit `--save` pins (scratch/
  operator override) and is never overridden.
- `run_df`: `--fallback-save` optional bootstrap override;
  units no longer pass it.
- `install-supervisor.sh`: `FALLBACK_SAVE` deleted;
  pre-flight resolves via derivation; no pointer + dated
  backups on disk = refuse exit 7 naming `--save` (no
  guessing which fort is live); no pointer + no backups =
  loud warning, install proceeds (fresh clone).
- `prune_backups`: `DEFAULT_SAVE` deleted; anchor derives
  from `--save-pointer`; neither = refuse.
- Units: df-main/fort-watch/prune-backups ExecStarts carry
  no save/anchor pin. Tests pin the ABSENCE of pins
  (`test_supervisor_s2.py`, `test_fort_reload.py` unit parse).

## Scratch proof (VM only, real live save copies)

Rig: `proof/fort-watch-lineage-anchor/rig.py`, log
`rig-log.txt`. Scratch save/state/unit dirs under
`~/workspace/urist-scratch/fort-watch-lineage-anchor`
(removed after; see Teardown). Real copies of live
`gen2-region6-01050-01-15` (world.sav 34,993,789),
`-0-01052-10-20` and `-0-01052-11-06` (35,638,295 each),
live pointer copied. No DF/daemon started (another track's
scratch DF was up; CPU discipline), no live units touched
(df-main/daemon/fort-watch active before and after).

1. OLD anchor: `newest_intact_backup(save_dir,
   "gen2-region7-00332-01-15")` → **None** (the defect, on
   the real region6 folders).
2. `install-supervisor.sh --install-only` against scratch
   state/save/unit dirs (stub systemctl/id, same seam as
   `tests/test_save_pointer.py`): pre-flight logs
   `lineage anchor derived from pointer:
   gen2-region6-01050-01-15`, `resolved
   gen2-region6-01050-0-01052-11-06`, rc=0; installed
   df-main/fort-watch ExecStarts carry no retired pin, no
   `--fallback-save`, no `--save`.
3. `fort_watch.py --state-dir <scratch> --save-dir
   <scratch> status` (no `--save`): anchor derived
   `gen2-region6-01050-01-15`, `newest_backup =
   gen2-region6-01050-0-01052-11-06`, rc=0.
4. Crash shape staged on the scratch copy (pointer folder
   `world.dat`-only, base loadable-but-stale — the
   live-observed signature; staging disclosed, restore
   mechanics unchanged): watcher started with the stale
   retired anchor refreshes `gen2-region7-00332-01-15 ->
   gen2-region6-01050-01-15`, restore finds
   `gen2-region6-01050-0-01052-10-20` (the 11-06 folder
   fell), stale base preserved aside (`-dead-*`), pointer
   repointed at restored base (source fort-watch-restore,
   date 1052-10-20), restored base `world.sav` sha256
   `b09df6a9…0271` == backup sha256.
5. `prune_backups.py --save-dir <scratch> --save-pointer
   <scratch pointer>` dry-run: anchor derived, plans
   against region6 lineage, rc=0, deletes nothing.

Honest limits: no scratch DF load of the restored folder
(restore copy mechanics unchanged and previously proven;
the change is anchor derivation, proven above on real save
folders). Live units still run the old pin until the
coordinator merges + reinstalls/restarts — deploy owed,
not done by this track.

## Tests

New/updated in `tests/test_save_pointer.py` (live region6
shape fixtures): derivation (truncated/full stem, stale pin
loses, asides excluded, missing base, ambiguity refuses +
pin disambiguates), resolve without fallback advances in
own lineage, missing pointer refuses, manual-save own
lineage, fort_watch refresh follows pointer + pinned stays,
fort_watch main derives/refuses, pruner derives/refuses,
install no-pointer refuses then `--save` bootstraps.
`test_supervisor_s2.py` / `test_fort_reload.py`: pins
asserted absent.

Suite: 9188 passed, 2 skipped, 13 deselected, 1973 subtests (exact AGENTS offline invocation). Ruff: clean (`ruff check src scripts
tests`).

## Teardown

No scratch stack was started (no DF, daemon, or Xvfb; no
ports/displays claimed), so no stack.json exists. Scratch
copies removed: `~/workspace/urist-scratch/fort-watch-lineage-anchor`
verified gone after the rig. Live stack untouched:
urist-df-main/urist-daemon/urist-fort-watch active after.

## Pre-push self-review

Logged in the commit/PR description and coordinator report:
diff re-read as critic — untrusted inputs (pointer JSON,
folder names) validated via existing validate_save_name /
read_pointer; ambiguity/missing-pointer paths refuse or
keep-current loudly, never guess; no duplicated derivation
(single helper in save_pointer, all consumers call it);
stale comments/docs updated (units, AGENTS.md,
docs/DAEMON.md, module docstrings); offline tests hit every
new path.
