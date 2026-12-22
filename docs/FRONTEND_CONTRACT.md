# Front-End Contract — Top-of-Mind directive (BEAGLE MIND RELAY)

Any front end (goose, pi, Claude Code, OpenClaw-over-MCP, future) can carry the
Beagle doctrine with exactly three integration points. Everything else is
Beagle-internal and front-end-agnostic.

## SSOT
Style guides are TOMLs. Global: `<config_root>/style_guides/guides/`
(`~/.config/beagle/...`, override with `$BEAGLE_CONFIG_ROOT`).
Project: `<repo>/<DIRNAME_UPPER>_STYLE_GUIDE.toml` (discovered walking up from
the scope dir; nearest overrides central — `beagle.style_guides.loader.discover_local`).
Rendered artefacts are never hand-edited; re-render from TOML.

## The one MCP surface (Beagle unified server, stdio)
- Tool `beagle_context_directive(scope_dir, phase, file_path)`
  - `phase="session_start"` → tiered per-turn doctrine (load-bearing tier),
    domain resolved from `scope_dir` (cwd_globs in `domain_map.toml`) plus any
    project-local guides.
  - `phase="fold"` / `"compact"` → compact slice (≤ 2048 B, COMPACT_MAX_BYTES).
  - `phase="file"` + `file_path` → extension-matched + local guides for that
    file (byte-identical to `ContextInjector.inject_for_file`).
  - Returns JSON: `{status, phase, scope_dir, domain, directive, layers,
    bytes, cap_ok}`. Unknown inputs → `status="error"`, never raises.
- Resource `beagle://top-of-mind` — same as session_start for the server cwd.

## The three integration points
1. **Session start** — call the tool with `scope_dir=<init dir>`,
   `phase="session_start"`; inject `["directive"]` into the system/top context.
2. **Context fold / compaction** — call with `phase="fold"`, inject the slice
   into the rehydration block. (Beagle's own fold path already appends the
   same slice to `~/.beagle/post_compaction_rehydration.txt` automatically.)
3. **File edit** (optional) — call with `phase="file"` + `file_path` before
   editing, for the file-scoped rules.

## goose specifics (already wired, no action needed by other fronts)
- Per-turn: tom extension reads `~/.config/goose/beagle_top_of_mind.xml`
  (`GOOSE_MOIM_MESSAGE_FILE`); freshness is driven every PostToolUse by
  `scripts/hooks/auto_compact.py` calling the mtime-guarded `render_canonical()`.
- Session start: `beagle-bootstrap` hook force-renders (SessionStart event).
- Fold/stop: `auto_compact.py` (PostToolUse) + `post_final_fold.py` (Stop).

## First-time setup of a repo
`beagle init --target <repo>` → writes `.goosehints`, `CLAUDE.md`,
`.goose/standards.md` (+ canonical home artefacts). Idempotent (byte-identical
on re-run).

## Hermes specifics (wired 2026-12-22 — P0–P5 pass 2)

Hermes is a hook-driven front end: doctrine is injected per turn by hooks (never a
static `SOUL.md` render), so prompt caching is preserved and ToM stays fresh.

- Hooks (`beagle-extension` plugin): `pre_llm_call` (per-turn ToM, steering from
  `<scope>/.beagle/steer.md`, one-time cost-budget warning), `pre_tool_call` (main-role
  workflow-tool denial, Beagle security gate with `warn|block|approve` mapping, Beacon
  file lock/unlock around edit tools), `transform_tool_result` (pre-edit file rules),
  `post_tool_call` (heartbeat, lock release, RAG mark), `post_api_request` (usage →
  cost ledger), `on_session_start/end/reset`, `post_compaction` (checkpoint + fold),
  `subagent_start/stop` (coord child attach, parent presence restore, telemetry).
- Role split (TOML `[meta.hermes_protocol.main]` / `[meta.hermes_protocol.subagent]`):
  the Hermes MAIN agent works directly and delegates with `delegate_task`; Beagle
  workflow tools are DENIED in the main session and reserved for subagents.
- Memory (`beagle-memory` MemoryProvider): owns `.beagle/progress.xml` + `memory.toml`
  in the system prompt (cap `[meta.extension.memory].max_system_prompt_bytes`, default
  6000). With `[meta.hermes].memory_in_system_prompt = true` the first-turn resume
  omits progress/notes (`beagle-extension turn --no-resume-memory`) so memory is not
  duplicated (P2-4).
- Context engine (`beagle-context`): fold_at from TOML (0.58 main, role-aware),
  stock compressor binding, Beagle checkpoint on compaction, `get_status()` lists both
  Beagle checkpoints (`beagle-extension checkpoint restore --id <id>`) and the Hermes
  `/rollback` filesystem store (`hermes checkpoints status`) (P2-5).
- Delegation (`beagle-routes` backend): routes `workflow` (default), `scout`, `review`.
  The workflow route description carries the stage-receipt `output_schema` template
  `{workflow,status,stages,errors,files_changed,verification}` (P1-2); `default_budget_usd`
  in `delegation.backends.beagle-routes` or per route passes a default budget (P1-5);
  route instructions add a verification gate (`tup_run`/`qup_check`) and strip the
  `delegation` toolset so workflow children are always leaves (P1-6).
- Commands: `/beagle-status`, `/beagle-recall`, `/beagle-doctor`, `/beagle-steer`,
  `/beagle-workflow`, `/beagle-checkpoint`. Tools from plugins: `subagent_workflow_status`
  (monitor), `tup_run`, `qup_check` (quality).
- Renderer target: hydration writes a `.hermes.md` pointer beside `CLAUDE.md`
  (existing files/symlinks untouched); `~/.hermes/SOUL.md` is intentionally left
  unchanged — ToM is injected per turn by hooks (P4-7).
- Cost/redaction: `[meta.hermes].budget_warn_usd` injects a one-time session cost
  warning; redaction patterns cover AGE/SOPS, private-key blocks, GitHub/AWS/Slack
  tokens; optional `tool_request` middleware runs when `[meta.hermes].semantic_firewall
  = true` (the `pre_tool_call` gate remains primary) (P4-2/P4-3).
- Optional stable system-prompt section (`[meta.hermes].system_prompt_section = true`)
  registered as `plugin-context-beagle` after memory; default false so ToM remains
  the single doctrine channel (P4-6).
- RAG reliability (P0-1/P0-2/P0-4): single-flight `flock` on `~/.beagle/instance_rag.lock`;
  default reingest target resolves `BEAGLE_PROJECT_ROOT` → `[paths].workspace_root` →
  cwd (never site-packages) → `~/Projects/beagle`; LanceDB rebuild writes the corpus in
  one `create_table` + full-scan verification, the swap path re-verifies the staged
  table before touching live, and successful swaps call `mark_fresh`.
- Durable work mapping (P3-1): Kanban cards / `/goal` are mapped to Hermes subagents
  running Beagle workflows with `qup`/`tup` gates; scheduled Beagle audits run via cron
  (`beagle-extension doctor --host hermes`); the OpenClaw task queue stays disabled for
  Hermes (`[meta.extension.tools].openclaw_tasks = false`).
