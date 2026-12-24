---
title: Shared skills
---

# Shared skills

Use a short `lessons.md` index to point agents at knowledge they can reuse across
tasks. A product overview explains who uses the product and how a workflow crosses
repositories. Each repository skill explains the part that repository owns.

## Set up the index

Under **Settings → General → Prompt context**, check **Lessons index path** and **Shared
skills folder**. The defaults are `lessons.md` in the workspaces folder and a
sibling `skills/` directory. If you set a custom skills folder, restart Kato.
Keep the `skills/` prefix in index links even when the folder has a different name.

If you already use a skills index, add rows to its table. Keep the marker at the
top. An unmarked lessons document keeps its existing behavior.

```markdown
<!-- skills-index -->
# Skills index

| If the task touches… | Read |
|---|---|
| Every task | [Conventions](skills/workspace-conventions.md) |
| Dependencies | [Repository map](skills/workspace-repository-map.md) |
| Product `shop-api`, `shop-web` | [Shop](skills/shop-product.md) |
| Repo `shop-api` | [API](skills/shop-api.md) |
| Repo `shop-web` | [Storefront](skills/frontend.md) |
| Tax calculations | [Tax rules](skills/tax-rules.md) |
```

For a task with just the `shop-web` checkout, Claude needs the index, conventions,
repository map, Shop overview and storefront skill. Adding `shop-api` adds the
API skill. The tax rules stay available on demand.

## What goes in each file

- **Product overview** — keep one short file per product. Describe the users,
  business vocabulary, workflows and confirmed reasons for decisions. For example,
  “A buyer can retry payment on an existing order until it ships.”
- **Repository skill** — add a **Project Overview** section to the existing skill.
  Describe its purpose, responsibilities, consumers, dependencies and the first
  files to inspect. Keep the engineering rules and lessons already there.
- **Repository map** — keep cross-repository relationships in
  `workspace-repository-map.md`. For example, “The storefront asks the API to
  retry payment. The API publishes the resulting order status.”

Near the end of a writable task, Kato asks the agent to update only facts the
task established or changed. It can propose a missing file and index row when
the scope is clear. Normal permissions apply. Check proposed edits for accuracy,
especially business intent. Read-only tasks leave the files alone.

## How Kato selects and checks reads

Kato looks at Git checkouts directly inside the task folder. In a standalone
checkout it considers only that checkout. Use the exact checkout names in
backticks in the first column, especially when the skill name differs. A linked
filename without its `.md` extension also matches a checkout name. Matching
ignores case and treats underscores and hyphens alike.

When a row matches, the gate also includes indexed **Every task** links and the
repository map. Each file counts once, even when several rows reference it.
Only existing, nonempty Markdown files inside the configured skills folder
qualify. Check the path, spelling and file contents if an expected skill is
missing. Avoid symlinks and links outside the folder.

If the matched skills total more than **80,000 bytes**, Kato defers individual
repository skills to keep large tasks manageable. Use the `-product.md` suffix
for product files so they stay required alongside the map and shared rules.
The hook checks the working directory, tool paths and explicit repository names
in commands to decide which repository skills to require. A shell script that
chooses repositories internally may give the hook too little information.
The agent still has instructions to read each skill before working in that repo.

Claude's tool hook normally blocks implementation until successful reads cover
every line of each required file. A partial read prompts Claude to continue at
the first missing line. Resuming the same session preserves coverage for
unchanged files. A new checkout or a changed file can trigger another check.

The hook can confirm delivery of text. It cannot establish comprehension.
Questions and reads remain available. If the hook cannot record progress or
repeated attempts fail, it lets work continue to avoid trapping the session.
Other agents that receive the skills instructions rely on those instructions
without Claude's read verification.

## Privacy and publishing

Treat the skills directory as shared information. Selecting relevant files saves
context but does not isolate products or change filesystem permissions. Content
an agent reads can reach its model provider. Leave out credentials, customer
details, private URLs and raw transcripts.

**Automatically push skills when a task is done** can publish Markdown changes
in a configured Git checkout, including product overviews. Keep that option off
and use a private folder outside Git for local-only storage.

## Add skills from GitHub

The shared skills above are your own knowledge files. Claude can also use ready-made
skills that other people publish.

1. Open the skill's `SKILL.md` on GitHub and copy the address.
2. In **Settings → Skills**, paste it and press **Add**. If the skill comes with
   scripts or runs commands, Kato lists them and asks first.
3. In a Claude chat, type `/` and pick it. Say what it should work on, then send.

The tab lists every skill on this computer with the time it was last updated.
**Update** gets the newest version from GitHub, and **Update all** does that for
every skill you added. If you edited a skill's files yourself, Kato asks before
replacing your changes. Some skills use others from the same repository: **Add them**
gets the ones you do not have.

Skills are saved in Claude Code's own folder, so they work in Claude Code too. Only
public GitHub repositories are supported. Codex chats and chats running in Docker
do not use these skills.
