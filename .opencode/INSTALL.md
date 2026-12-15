# Installing Trail of Bits Skills for OpenCode (v2)

## Prerequisites

- [OpenCode.ai](https://opencode.ai) **2.x** — check with `opencode --version`.
  This install path uses the v2 plugin manager (`opencode plugin …`); v1
  used a different mechanism and will not load this package.

## Installation

Install from the git repository into your global configuration:

```sh
opencode plugin add trailofbits-skills@git+https://github.com/myphsto/trailofbits-skills.git
```

If your build rejects that spec, the docs also show standalone forms:
`opencode plugin add github:myphsto/trailofbits-skills`, or a full
`git+https://…` URL.

Start a new OpenCode session (the server loads plugins at startup). The
plugin registers every skill under `plugins/*/skills/` in this repository.

Verify the install:

```sh
opencode plugin list    # trailofbits-skills should be listed
```

…and inside a session, ask "list your skills" — the Trail of Bits skills
should appear among them.

OpenCode keeps its own plugin install. If you also use Claude Code, Codex, or
another harness, install separately for each one (they share this repo's
marketplace metadata, not OpenCode's package cache).

## Local development

To test a local checkout without installing it, run OpenCode **from inside**
the cloned repository — `.opencode/plugins/trailofbits-skills.js` is
auto-discovered and registers all skills when the server boots.

Proof that the entrypoint loads — deterministic and offline (no provider, no
model calls): run the same contract check CI runs. It drives the plugin's v2
`setup()` under Node.js against a recording context and asserts every on-disk
skill gets registered:

```sh
python3 .github/scripts/check_opencode_loadability.py
```

A pass prints `OpenCode 2.x plugin contract holds … registered N skills`; a
failure names what broke — an import error, a throwing `setup()`, or exactly
which skill is missing or extra. Avoid `opencode run --print-logs` as this
proof: on v2.5.1 the load path boots an agent session, which either spends
model calls or hangs past any timeout budget.

## Updating / removing

```sh
opencode plugin check            # which installed package plugins have updates
opencode plugin update           # update all outdated (or pass one as <target>)
opencode plugin remove trailofbits-skills@git+https://github.com/myphsto/trailofbits-skills.git
opencode plugin list             # what is currently configured
```

The install is a git-backed package spec. Some builds pin the resolved
dependency in a cache, so a restart alone may not pick up a new commit — run
`plugin update`, or remove and re-add if it does not appear. To pin a specific
commit (this repo has no release tags yet), append `#<commit-sha>` to the spec;
confirm your 2.x build honours that fragment before relying on it.

## Troubleshooting

### Plugin not loading

1. From a checkout of this repository, run the contract check (Node.js only —
   no opencode binary, no provider):

   ```sh
   python3 .github/scripts/check_opencode_loadability.py
   ```

   A pass proves the entrypoint imports and registers every skill; a failure
   names what broke — import error, throwing `setup()`, or missing/extra skills.
2. Confirm it is configured: `opencode plugin list`.
3. Check you are on OpenCode 2.x: `opencode --version`.

### Skills not found in a session

1. Plugins register skills at server startup — start a new session after
   installing or updating (a running session does not pick up changes).
2. First confirm the plugin itself loaded, as above; if it did not, no skill
   can be missing by accident — check that step instead.
