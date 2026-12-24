# Kato Rules

This repository uses Kato to implement YouTrack tasks and fix review comments.

# Git
do not do any git commit or push. let me inspect the changes

## Hard rules

- **Do not write code that already exists — search before writing.** Before adding any helper, hook, component, util, constant, or service method, `rg` for an existing one and reuse it. Duplicated logic and orphaned (uncalled) code are both defects.

### One capability = ONE service, tested, and GATED — this is how all work is done

Every capability (moving a ticket, posting to Slack, deciding an agent's status, choosing a task's branch, …)
lives in ONE service or core-lib, and every feature that needs it CALLS it. A feature never re-implements it,
never calls the layer beneath it directly, and never wraps it in its own try/except + log copy. Copies drift:
the move to In Progress had three, each with its own logging and its own idea of when, and the gaps between
them left tickets in Open while kato worked on them (2026-11-13).

When you build or touch a capability, all four of these, or it is not done:

1. **One home.** One module/class owns it (a core-lib when it is generic — see "New capability = own core-lib").
   Callers choose only what is truly theirs (e.g. `move` raises vs `try_move` logs) — never re-code the logic.
2. **Every caller goes through it.** `rg` for every existing caller of the layer beneath and repoint ALL of
   them in the same change. A feature added later reuses it: search first.
3. **Tested for real, 100%.** 100% line + branch coverage of the service; real objects (real services, real
   stores on disk, real git) wherever possible, an in-memory stand-in only at the network edge (a tracker's
   HTTP client), and no `Mock` when a real object or a plain stand-in can do it. Test each real caller too.
4. **Gated.** A test that reads the SOURCE (AST) and fails the build when anything but the service calls the
   layer beneath it, naming file:line — and prove the gate by planting a violation once and watching it fail.
   A rule nobody enforces is a rule the next feature breaks.

**A check that shows in more than one place is ONE capability.** A "Test connection" button, a status banner
and a background check of the same thing (can kato reach Jira?) must read and write the SAME service — never a
banner fed by one path while the button runs another. On 2026-11-15 the button said "Connected" while the banner
kept saying kato could not reach Jira: the banner read the startup error, the scans kept their own status, the
button checked the form, and a fix saved in Settings reached none of them. Now: `connection_health.py` is the one
status (the startup check, the scans and the review scan report into it; the banner reads only it) and
`connection_recheck.py` is the one "put the saved settings to work, or check again" (a good test, a save and the
startup retry loop all call it), gated by `tests/test_connection_recheck.py` `OneSourceGateTests`. Before you add
a button, a banner or a poll for something kato already checks, find that check and call it.

Reference: `kato_core_lib/data_layers/service/task_moves.py` (`TaskMoves`, every ticket move: In Progress /
In Review / Open / Done, every tracker and local tasks) + `tests/test_task_moves.py` (real
`LocalAwareTaskStateService` + `LocalTaskStore`, every caller, and `SingleMoverGateTests`). The agent-status
rule (one derivation, `agentStatus.js`) and the core-lib agnostic gate follow the same idea.

### No redundancy — checks to run before you finish

- **Frontend duplication:** `cd webserver/ui && npm run dedup` (jscpd). Only the two annotated intentional clones are allowed; any new clone is a regression — dedupe it or annotate why it must stay. The gate fails (exit 1) above 0.3% duplication.
- **Backend dead imports:** `python -m pyflakes kato_core_lib webserver/kato_webserver`. The only expected hits are the intentional package re-exports in `comment_core_lib/__init__.py`, `data_layers/data/fields.py`, and `workspace_manager.py` (pyflakes ignores their `# noqa`), plus a couple of known unused locals. Any **new** unused import in a service/helper is dead code — remove it.
- **Orphan code:** a function, class, constant, or file with zero non-test callers is dead — delete it together with its dedicated test, unless it is an entry point (CLI subcommand, Flask route, `main`) or a documented intentional stub.
- **No shim / barrel files:** after extracting shared code, repoint importers to the canonical path and delete the re-export. A package `__init__.py` exposing its own package's API is the only allowed re-export.

### Core-libs stay kato-free — ENFORCED, do not regress

This keeps regressing during feature work, so it is now a build gate. **The rule:**
every `KATO_*` variable and the `kato` brand live ONLY in `kato_core_lib`. **No
other core-lib** (`agent_core_lib`, `claude_core_lib`, `codex_core_lib`,
`grok_core_lib`, `opencode_core_lib`, the provider/git/ticket libs,
`provider_client_base`, …) may contain the string
`kato` ANYWHERE — not in source, not in tests, not in comments, not in env-var
names. A lib's tests test only that lib; only `kato_core_lib`'s own tests may say
`kato`.

- **When a feature needs kato config inside a lib, do NOT read `KATO_*` there.**
  The lib reads a GENERIC name (`AGENT_IGNORED_REPOSITORY_FOLDERS`,
  `CLAUDE_SESSIONS_ROOT`, `AGENT_WORKSPACES_ROOT`, …) or takes the value via a
  constructor/param. `kato_core_lib` OWNS the `KATO_*` operator config and
  **bridges** it — e.g. `kato_core_lib._export_agent_env_from_kato_config()`
  (called in `KatoCoreLib.__init__`) exports `AGENT_IGNORED_REPOSITORY_FOLDERS`
  from `KATO_IGNORED_REPOSITORY_FOLDERS`, and the session dir is passed in via
  `ClaudeSessionManager.from_config(..., state_dir=...)`. Add new bridges the
  same way; never reach back into `KATO_*` from a lib.
- **The gate:** `python -m unittest tests.test_corelib_agnostic_gate` (runs in
  `kato test`). It is a ratchet — clean libs are LOCKED at 0 kato lines; libs
  with known debt have a ceiling that may only go DOWN. Adding a `kato` ref to a
  clean lib, or increasing a dirty lib's count, FAILS the build. **Fix the code,
  never raise the ceiling.** Lower a ceiling whenever you clean a lib.
- When de-katoing TEST files, do not blanket `sed s/kato/.../` — it corrupts
  identifiers (method names → spaces = SyntaxError) and agnosticism-guard string
  literals. Replace fixture values + comments individually; turn
  `assertNotIn('KATO_…')` guards into positive `assertIn('AGENT_…')` assertions.

### Refactors: never leave the tree red — ENFORCED by habit, not by CI

A refactor is not "in progress" between turns. It is finished, or it is
reverted. Every rule here exists because it was broken once and the operator
watched the cleanup.

- **A turn ends green.** Before reporting anything — done, partly done, or a
  status update — the affected test modules pass AND `python scripts/run_all_tests.py`
  is green (all 24 roots; `discover -s tests` alone does not count). If a move
  cannot be finished in the turn, `git stash` / revert it. Never hand back a
  tree with failing tests in it.
- **Move code by AST span, never by regex over `def`.** A `^\s*def ` match cuts
  through docstrings and decorators. Use `ast.FunctionDef` `lineno`/`end_lineno`
  (decorators included) to lift exact spans, and derive the new module's imports
  from the moved code's names — never guess them.
- **Never blanket-regex a test directory.** Rewrites of call sites are enumerated
  per file and per symbol, then diff-reviewed before the suite runs. Two classes
  in this repo share method names and a `service` variable; a broad pattern
  silently edited the wrong one, twice.
- **Run the affected module after EVERY mechanical step**, not once at the end.
  A 100-site rewrite verified only at the end cannot tell you which site broke.
- **No type-sniffing dependency injection.** Never decide what an injected
  argument means by `callable(x)` / `isinstance(x, …)` — a `Mock` is callable, so
  "callable means it's a getter" silently handed every test a child mock. Late
  binding is declared explicitly with `later(host, 'attr')` /
  `call_later(host, 'method')` (`kato_core_lib/helpers/late_binding.py`);
  anything else passed in is the collaborator itself.
- **Extraction order:** move → repoint importers → delete the original (no
  re-export shim, see above) → gate → commit that cut before starting the next
  one. One cut per commit keeps each independently revertible.

### Reuse these before writing your own

- **Frontend (`webserver/ui/src/`):** `hooks/` (data-load + save state machines — `useSettingsResource`, `useRestartingSave`, `useSessionOption`, `usePolling`, `useBusyAction`; plus `useAutoSizeTextarea`, `useEscapeKey`, `useDismissOnOutsidePointerOrEscape`), `utils/` (`apiErrorMessage`, `cx`, `storage`, `pluralize`/`countNoun`, `clipboard`, `basenameOf`, `settingsSource`, `katoTags` for `kato:` tag prefixes/builders), `stores/toastStore.js` — use `toast.errorFromResult(result, {...})` / `toastResult(...)` for API-result toasts instead of hand-rolling the `{ kind: 'error', message: apiErrorMessage(...) }` envelope — and `components/settings/` panel scaffolding (`SettingsPanelBody`, `SettingsActions`, `RestartBanner`).
- **Backend:** `kato_core_lib/helpers/*_utils.py` — e.g. `kato_home_path` for any `~/.kato/<file>` path, `task_lookup_utils` (`find_task_by_id`, `task_id_matches`) for locating a task, `dotenv_utils` for `.env` parsing, `kato_tag_utils` for building/parsing any `kato:` task tag. Cross-`*_core_lib` duplication is the ONE intentional exception: the black-box libs must not import each other.

## Architecture

- Keep orchestration logic in services.
- Keep components free of heavy logic; move overlapping, reusable, or similar behavior into helpers or shared services instead of scattering it inside a component.
- Keep external API calls inside clients and data-access layers.
- When `AgentService` starts accumulating a second coherent workflow cluster, split it into a dedicated service and inject that service through the constructor instead of adding more private helper methods there. Preflight/startup logic such as model-access checks, blocking-comment retries, repository resolution, branch preparation, and push validation should live in a dedicated service rather than in `AgentService`.
- **`kato_core_lib/kato_core_lib.py` is composition-only.** Its job is to build the dependency graph (instantiate clients, services, validators) and inject them into `AgentService`. Do not add helper functions, prompt templates, config-key parsing, factory builders, or any other domain logic there. If a feature needs a small builder or parser, put it next to the feature: a classmethod on the owning service, a module-level helper in the service's file, or a `kato_core_lib/helpers/*_utils.py` module. The only content `kato_core_lib.py` should grow when you add a feature is more constructor calls and more keyword arguments.
- If a service starts collecting a grab-bag of pure helpers, formatting functions, or repeated logging wrappers, move them into `kato_core_lib/helpers/*_utils.py` or split them into a smaller service instead of keeping one oversized file.
- Do not add pass-through helper methods on `KatoCoreLib` when the service can be used directly.
- Prefer constants from `kato_core_lib/data_layers/data/fields.py` over free-text field names.
- **Never hand-write `kato:` task-tag strings** (`'kato:repo:...'`, `'kato:triage:...'`, `'kato:wait-...'`). Every kato tag is namespaced under `KATO_TAG_NAMESPACE` in `fields.py` and each segment (`repo`, `triage`, …) is defined once; build and parse tags through `kato_core_lib/helpers/kato_tag_utils.py` — `build_repository_tag` / `repository_id_from_tag` / `is_repository_tag` / `build_triage_tag` / `build_kato_tag`. The web client mirrors these in `webserver/ui/src/utils/katoTags.js` (`REPOSITORY_TAG_PREFIX`, `buildRepositoryTag`, …) — use it instead of typing the prefix into JSX, and keep the two files in sync.
- Reuse existing utilities before introducing duplicate helper logic.
- Do not create compatibility shim modules, barrel exports, or `__all__` re-export files; import from the real module directly.
- Put shared utility modules under `kato_core_lib/helpers/` instead of scattering them across service or root packages, and name them with the `_utils.py` suffix.
- Put validation rules under `kato_core_lib/validation/` instead of `data_layers/service/validation/`.
- Give each service class a short responsibility comment or docstring. If the description clearly contains more than one job, split that class into smaller collaborators instead of letting it grow.

## Required Behavior

- Read the full task context before changing code.
- Prefer small, direct changes over broad refactors.
- Keep the existing project structure and naming patterns.
- Do not add dependencies unless they are clearly required.
- Make configuration-driven behavior live in config or environment variables, not hardcoded values.
- Process assigned tasks sequentially, one after the other.
- Do not let work from one task leak into another task's branch, commit, pull request, or summary.
- Before starting a new task in a repository, verify the repository is clean and on the destination branch.
- When a task finishes, make sure all intended changes are committed and pushed before treating the task as ready for review.
- After publishing task work, return the repository to the destination branch and verify that branch switch succeeded before any later task can start.
- Do not mark a task as done, ready for review, or successfully published unless the branch is actually in a publishable state.

## Testing

- **Real data, real tests — mocks are the LAST resort.** Default to exercising the actual code against real inputs: real git repos/branches/commits (see `tests/test_repository_service_real_git.py` — a real bare origin + clones, real `git` subprocess), real on-disk `WorkspaceService` + `LocalCommentStore` (see `tests.chaos_lib`), real files, real payloads. A test that `MagicMock`s the very method under test (or its key dependency) proves nothing — it asserts the mock, not the code. Only stub the genuinely-unreachable boundary (outbound network / provider APIs), and stub only THAT boundary, never the logic you're testing. When you find yourself reaching for `MagicMock`/`SimpleNamespace`, stop and ask "can I make this real?" — usually you can (a tempdir, a real object, a real git init). If a whole class of behavior can only be tested by mocking it, that's a design smell to fix, not to paper over.
- Write tests for new behavior when possible.
- Prefer focused unit tests close to the changed behavior.
- Run the relevant tests before opening a pull request.
- If tests fail, fix the code or the tests and rerun them until they pass.
- Add edge-case coverage for malformed payloads, retries, timeouts, and degraded downstream behavior when relevant.
- **Trust the gut.** If anything in the change feels even slightly under-tested — a new branch, a new exception, a new fallback, an interaction between two existing layers — write the test before moving on. Don't talk yourself out of it because "the happy path is covered" or "it would be over-testing." If you're considering whether a case needs coverage, the answer is yes; add the test.
- When fixing a real bug surfaced by the user, the regression test is a *requirement*, not optional. Each bug fix should ship with a test that fails on the old code and passes on the new.
- In tests, prefer existing entities and shared test helpers over ad hoc objects.
- Do not add test bootstrap shims or fake package injectors to work around missing required dependencies.
- Tests in this repository must run against the real installed packages and should fail fast if those packages are missing.
- Never reintroduce `tests/bootstrap.py`-style import patching, `sys.modules` injection, or fake package facades for required dependencies.
- If a test only passes with a shim, fix the environment or update the test to use the real package API instead of recreating the package in tests.
- Do not mock third-party libraries or `core-lib` behavior when the real installed package can be used directly in the test.
- Do not add mocks just to force a preferred exception type or API shape if the real library behavior is acceptable.
- Prefer lightweight real objects and real library calls over `Mock()` or `SimpleNamespace()` when the dependency is already cheap and deterministic.
- Add explicit tests for workflow boundaries when they change, especially:
  - sequential task processing
  - clean-worktree validation before starting the next task
  - commit and push requirements before publish
  - returning to the destination branch after publish success or failure
  - refusing to continue when branch or workspace validation fails

## Safety

- Do not remove user code unless it is part of the requested fix.
- Do not use destructive git commands.
- Preserve configuration compatibility unless the task explicitly changes it.
- Keep logging clear on any swallowed exception or degraded path.
- Do not add fallback code that hides missing required packages; required runtime dependencies should fail fast instead of being silently skipped or patched around.
- Do not add fallback config-shape handling for required settings; access the expected config directly and let invalid config fail fast.
- Do not add thin wrappers around upstream library methods unless they provide real domain behavior for this app.
- Do not translate upstream exceptions into local ones unless the boundary needs a deliberate application-level contract.
- Do not assume a task is safely published just because a branch exists or a summary was returned.
- Fail fast when commit, push, branch-reset, or publish preconditions are not met instead of silently continuing.

## Output

- Keep code readable.
- Reuse existing utilities instead of duplicating logic.
- Log failures clearly when a flow continues after an error.
- Before opening a pull request, make sure the implementation prompt instructions were followed, especially around tests.
- Do not present guesses, plans, or likely causes as confirmed facts.
- Do not rely on stack traces alone when debugging remote integrations. When possible, reproduce the failing remote/API call directly with the real endpoint and auth so the fix is based on the actual response, not only the traceback.
- In commentary and final responses, clearly separate:
  - what was directly observed in code, logs, or tests
  - what is an inference
  - what is the planned fix
- Do not say something is implemented, fixed, or validated until the code change and verification actually happened.

## Code Style

### Philosophy

This codebase favors:

- clarity over cleverness
- explicit structure over magic
- minimal output over verbosity
- small reusable helpers over duplication

The goal is to keep the code:

- easy to read
- easy to modify
- predictable during execution

### Naming Conventions

- Keep each dedicated module and its primary class aligned in name.
- Use `snake_case.py` for the file name and `CamelCase` for the class name.
- For example, a `StartupDependencyValidator` class should live in `startup_dependency_validator.py`, not a differently named utility file.
- Keep the branding image at the project root as `kato.png`.

### Class Declarations

- Always declare a base class explicitly. When a class doesn't extend anything else, write `class Foo(object):` instead of the bare `class Foo:`. This applies to data containers, namespaces, and ordinary services alike.
- The two are functionally identical in Python 3, but the explicit form makes it obvious at a glance that this is a new-style root class and matches the rest of the codebase. Files like `kato_core_lib/data_layers/data/fields.py` and the streaming-session classes follow this pattern; new code should match.

### Avoid Duplication

- If logic or values appear more than once, extract them.
- Extract repeated paths, hosts, filenames, and project names into constants.
- Extract repeated domain terms, status labels, and other shared string literals into constants when they are reused across multiple call sites or modules; do not create constants for one-off local prose.
- Extract repeated workflow steps such as git, scp, and path building into helpers.
- Prefer small reusable helpers over copy-pasted branches of similar code.
- When service-layer orchestration repeats the same control-flow, error handling, or logging pattern, extract a small private helper in that service before introducing a broader shared abstraction.
- When a service file starts carrying two different responsibilities, split the responsibilities into dedicated service/helper classes and keep the remaining class focused on one job.
- When deduplicating code, preserve the existing behavior, task-state transitions, log messages, and test-visible outputs unless the task explicitly requires changing them.

### Comments

- Comments must be short — **max 2 lines, simple, only when the *why* is non-obvious**. No paragraph explanations, no rationale dumps, no "why this approach vs that approach" essays. If you find yourself writing more than two lines, the explanation belongs in a PR description or a design doc, not the code.
- Do not reformat files. Pull-request diffs should show only the changes that were made — no whitespace churn, no import reorders unrelated to the change, no quote-style flips.

---

## React UI rules (`webserver/ui/`)

The planning UI under [`webserver/ui/`](webserver/ui/) is a small Vite + React app. The rules below apply only to JS/JSX files there; they don't apply to Python.

### Tooltips

When adding or changing hover help, use the [Kato tooltips skill](.agents/skills/kato-tooltips/SKILL.md).
All hints share the same renderer, including task previews and disabled actions.

### Never hide a button — disable it and say why

**A button that cannot be used here stays on screen, disabled, and its tooltip says WHY** (operator, 2026-11-28:
"don't hide buttons, this is bad ui"). A hidden button cannot explain itself: the operator looks for it, does not
find it, and has no way to learn whether it exists, moved, or is off for this task. Hand over vanished on every task
created in kato, and the operator asked where it was.

- The tooltip names the action AND explains WHY — how the action works and what is missing for it here, not just
  what state the thing is in. "Not available for this task: it was created in kato" was not enough (operator: "explain
  why"); this is: `Hand over is off for this task. Hand over gives a task to a teammate through its ticket: kato
  assigns the ticket to them in YouTrack or Jira, and their kato picks it up from there. This task was created here in
  kato, not in a ticket system, so there is no ticket to assign — only your kato knows about it.` Never just
  "disabled", never an env var name. When the server knows the reason, show ITS words (`HandOverButton` shows the
  route's `reason`, written in `task_handover.py`).
- Each state gets its own words: still checking ("kato is checking whether…"), could not check ("the server isn't
  responding…"), and every real refusal. An answer with no reason still says something.
- Same pattern as the header's git buttons (`gitBlockedReason` in `SessionHeader.jsx`): `disabled={…}` +
  `data-tooltip={reason || whatItDoes}`. `.session-action:disabled` keeps its tooltip on hover.
- Test it: the button is THERE, disabled, with the reason — never `toBeNull()` for "not available".
- Not covered: two buttons sharing one place as a toggle (Stop ⇄ Resume), and a whole panel that is not open.
  The rule is about an action the operator could expect to find and cannot use right now.

### No logic inside JSX

**The JSX returned from a component renders variables and components — nothing else.** All logic, including conditions, loops, and derived values, is computed before the `return` statement and assigned to a variable.

#### Anti-patterns to avoid

```jsx
// ❌ Inline logic / conditions / mapping inside JSX
{props.items && props.items.length > 0 && <List items={props.items} />}
{condition && renderMobileOnly()}
{otherCondition ? <ComponentA /> : <ComponentB />}
{options.map((item) => <Row {...item} />)}
```

```jsx
// ❌ Creating JSX unconditionally then hiding it
const content = <ExpensiveLabeledInputWrap>...</ExpensiveLabeledInputWrap>;
return <div>{condition ? content : null}</div>;
```

#### Good patterns

```jsx
// ✓ Extract condition + render call to a variable, BEFORE return
const mobileOnly = props.is_mobile_app_available && renderMobileOnly();
return (
  <div>
    {mobileOnly}
  </div>
);
```

```jsx
// ✓ Compute derived values before return
const isEmpty = items.length === 0;
const content = isEmpty ? <Empty /> : <List items={items} />;
return <div>{content}</div>;
```

```jsx
// ✓ For mapped lists, build the array before return
const rows = items.map((item) => <Row key={item.id} {...item} />);
return <ul>{rows}</ul>;
```

The `&&` and `?:` operators inside JSX *are* logic. Extract them.

### Component logic extraction

- **Components contain rendering only.** Any computation that isn't rendering — data transformations, filtering / grouping, set/map building, index translation, validation, domain rules, derived selectors — lives in a helper file, not in the component.
- **Rule of thumb:** if a block of code could be unit-tested without mounting React, it does not belong in the component. Move it to the nearest domain-appropriate helper (e.g. `<Feature>Helpers.js` next to the component file) and import it.
- **Where helpers live:** next to the feature, not in a top-level catch-all utilities module.
- **What stays in the component:** state (`useState`, `useReducer`), refs, effect wiring, call sites for helpers, prop plumbing, and JSX. Nothing else.
- **What specifically moves out:** `new Set()`/`new Map()` builders, `.forEach`/`.filter`/`.reduce` over props or derived data, boolean derivations beyond a single `&&`/ternary, loops that produce strings or objects for downstream use.

### Single Responsibility Principle for components

**One component does one thing.** A component renders one feature; it does not also contain three sibling features wedged into the same file.

Concrete checks before adding code to an existing component:

- **Does the new code share state with what's already there?** If no — it belongs in its own component, not bolted onto this one.
- **Could a future reader summarise the component in one sentence after the change?** If "renders the chat header AND formats four kinds of toasts AND owns the adopt-session modal AND…" — the component is doing too much; split.
- **Are the new computations testable on their own?** If yes, extract them to a sibling helper (see "Component logic extraction" above) so the component stays small and the logic gets covered by node-only tests.
- **Is the file growing past ~200 lines of JSX + handlers?** That is a signal — not a hard rule, but worth pausing — to check whether the component has accumulated multiple responsibilities.

When in doubt, prefer two small components over one branching component. The render path of each stays cheap; the diff of each future change stays small.

### Arrow functions

Always use curly braces `{}` and an explicit `return` in arrow functions. Never use the implicit-return (expression body) form.

```jsx
// ❌ Bad
const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (value, min, max) => Math.min(Math.max(value, min), max);

// ✓ Good
const lerp = (a, b, t) => {
  return a + (b - a) * t;
};
const clamp = (value, min, max) => {
  return Math.min(Math.max(value, min), max);
};
```

The exception is one-line callbacks passed inline (`items.map((x) => x.id)`); the rule targets *named* arrow functions you'd otherwise debug or step through.

### Styling

- **Styles are authored in SCSS, not plain CSS.** Edit [`webserver/ui/src/styles/constants.scss`](webserver/ui/src/styles/constants.scss) (design tokens) and `app.scss`, then run `npm run build:css` (in `webserver/ui`) to compile [`webserver/static/css/app.css`](webserver/static/css/app.css). **Never edit `app.css` directly — it is generated.** Don't introduce CSS-in-JS or styled-components.
- **No magic numbers.** Every color, space, radius, and font size comes from a `constants.scss` token: `$C-*` (colors), `$SPACE-*`, `$RADIUS-*`, `$TEXT-*`. Never hardcode a hex or px value in `app.scss`; reuse the nearest existing token, and add a new one only when none fits.
- **The color palette is deduplicated and stays that way:** at most 4 alpha variations per base color, and the base colors are kept perceptually distinct (≈ΔE ≥ 8). Before adding a color, find the nearest existing `$C-*` and reuse it; fold a near-duplicate into its neighbour rather than adding a token.
- Keep class names short and component-scoped (`status-bar`, `tab-forget-btn`, `files-tab-repo-header`). Don't introduce BEM (`__` / `--` separators).

### Tool preferences

- For file searches and grep work, prefer `rg` (ripgrep) over `find` + `grep`. Always scope: `rg "pattern" webserver/ui/src --type js -l`.
- For single-line edits / deletions, `sed -i` is fine. Don't read an entire file just to find one key — search first.
- Don't run `git diff` / `git status` reflexively at the start or end of a turn — the conversation already records what you changed. DO reach for git when you actually need history: `git log --follow -- <path>`, `git show <commit>:<path>`, `git blame`, and `git restore --source=<commit> -- <path>` to bring a file back to an earlier state. Branch/publish commands (`commit`, `push`, `pull`, `merge`, `rebase`, `reset`, `checkout`, `switch`, `branch`) belong to the orchestrator and are blocked.
