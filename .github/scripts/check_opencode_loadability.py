#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Check that this marketplace's skills load through OpenCode 2.x.

Two phases: a static walk of `plugins/*/skills/*/SKILL.md` frontmatter — a
checker that inspects nothing must not pass — and a Node.js contract probe
that imports the plugin, drives its documented v2 `setup()` against a fake ctx,
and asserts the registered skill set exactly equals what is on disk.

Why a contract probe instead of running `opencode`: OpenCode 2.x's only load
path boots an agent session that either makes free-tier model calls or hangs
past any timeout (verified in a credential-scrubbed environment), while
per-skill registration stays invisible in every channel a CI gate can read.
Driving `setup()` directly tests everything this repo owns — discovery,
frontmatter parsing, the registered name set — offline with zero model calls.

Not covered: drift in OpenCode's own ctx API shape; that needs an OpenCode
release to notice, and no CI here can watch for it without paying for live
sessions.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ID = "trailofbits-skills"
PLUGIN_REL_PATH = ".opencode/plugins/trailofbits-skills.js"

# Raw constant on purpose: no .format()/f-string, so the JS braces stay intact.
PROBE_JS = r"""
import { pathToFileURL } from 'node:url';

const [pluginPath, pluginId, expectedJson] = process.argv.slice(2);
const expected = new Set(JSON.parse(expectedJson));

let failures = 0;
function fail(message) {
  failures += 1;
  console.error(`contract-probe: FAIL — ${message}`);
}

// --- import ---------------------------------------------------------------
let mod;
try {
  mod = await import(pathToFileURL(pluginPath).href);
} catch (err) {
  fail(`import failed for ${pluginPath}: ${err && err.message ? err.message : err}`);
  process.exit(1);
}

const plugin = mod && mod.default;
if (!plugin || typeof plugin !== 'object') {
  fail('default export is missing or not an object');
  process.exit(1);
}
if (plugin.id !== pluginId) {
  fail(`default export id is ${JSON.stringify(plugin.id)}, expected ${JSON.stringify(pluginId)}`);
  process.exit(1);
}
if (typeof plugin.setup !== 'function') {
  fail('default export has no callable setup()');
  process.exit(1);
}

// --- drive setup() with a recording fake ctx ------------------------------
const added = [];
try {
  await plugin.setup({
    skill: {
      transform: (apply) => apply({ add: (skill) => added.push(skill) }),
    },
  });
} catch (err) {
  const stackTop = err && err.stack ? String(err.stack).split('\n').slice(0, 4) : [];
  fail(`setup() threw: ${stackTop.length ? stackTop.join(' | ') : String(err)}`);
  process.exit(1);
}

// --- assert the registered set -------------------------------------------
const badShape = added.filter((s) => !s || typeof s.name !== 'string' || s.name.length === 0);
if (badShape.length > 0) {
  fail(`${badShape.length} registered skill(s) lack a non-empty string name`);
}

const registered = new Set(added.map((s) => s && typeof s.name === 'string' ? s.name : ''));
const missing = [...expected].filter((n) => !registered.has(n));
const extra = [...registered].filter((n) => !expected.has(n));

if (missing.length > 0 || extra.length > 0) {
  const show = (arr) => arr.slice(0, 10).join(', ') +
    (arr.length > 10 ? ` (+${arr.length - 10} more)` : '');
  const missingShown = missing.length ? show(missing) : 'none';
  const extraShown = extra.length ? show(extra) : 'none';
  fail(`registered skill set does not match the on-disk skills: ` +
    `missing=${missingShown} extra=${extraShown}`);
}

if (failures > 0) {
  process.exit(1);
}
const ok = `contract-probe: OK — setup() registered ${added.length} skill(s); `;
console.log(ok + 'names match the on-disk set exactly');
"""


def discover_expected_skills(repo: Path) -> dict[str, Path]:
    skills: dict[str, Path] = {}
    plugins_dir = repo / "plugins"

    if not plugins_dir.is_dir():
        return skills

    for plugin_dir in sorted(plugins_dir.iterdir()):
        if not plugin_dir.is_dir():
            continue

        skills_dir = plugin_dir / "skills"
        if not skills_dir.is_dir():
            continue

        for skill_dir in sorted(skills_dir.iterdir()):
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.is_file():
                continue

            # Normalize line endings once so CRLF files parse identically to LF
            # (the JS frontmatter parser tolerates both).
            content = skill_md.read_text(encoding="utf-8").replace("\r\n", "\n")
            if not content.startswith("---"):
                continue

            match = re.match(r"^---\n(.*?)\n---", content, re.DOTALL)
            if not match:
                continue

            frontmatter_text = match.group(1)
            name = None
            description = None

            for line in frontmatter_text.split("\n"):
                if ":" not in line:
                    continue
                key, _, value = line.partition(":")
                key = key.strip()
                value = value.strip().strip('"').strip("'")

                if key == "name":
                    name = value
                elif key == "description":
                    description = value

            if name and description:
                skills[name] = skill_md

    return skills


def validate_skill_names(skills: dict[str, Path], errors: list[str]) -> None:
    """Validate that skill names match OpenCode naming rules."""
    name_pattern = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

    for name, path in skills.items():
        if len(name) > 64:
            errors.append(f"{path}: name exceeds 64 characters ({len(name)})")
        if not name_pattern.match(name):
            errors.append(
                f"{path}: name '{name}' must be lowercase alphanumeric "
                "with single hyphen separators"
            )

        expected_name = path.parent.name
        if name != expected_name:
            errors.append(
                f"{path}: frontmatter name '{name}' does not match directory name '{expected_name}'"
            )


def run_contract_probe(
    repo: Path, node_bin: str, expected_names: list[str], timeout: float
) -> list[str]:
    """Import the plugin in Node and assert setup() registers exactly `expected_names`.

    Returns an empty list when every assertion holds.
    """
    sandbox = tempfile.mkdtemp(prefix="oc-contract-")
    probe_path = os.path.join(sandbox, "probe.mjs")
    Path(probe_path).write_text(PROBE_JS, encoding="utf-8")

    # No environment scrubbing needed: Node performs no network calls and makes
    # no model requests — the plugin only reads files under the repo. Inherited
    # env kept so a developer's NODE_OPTIONS still applies locally.
    try:
        argv = [
            node_bin,
            probe_path,
            str(repo / PLUGIN_REL_PATH),
            PLUGIN_ID,
            json.dumps(sorted(expected_names)),
        ]
        result = subprocess.run(
            argv,
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=int(timeout),
        )
    except subprocess.TimeoutExpired:
        return [f"contract probe timed out after {int(timeout)}s (node import of the plugin hung?)"]
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)

    if result.returncode == 0:
        return []

    lines = (result.stdout or "").splitlines() + (result.stderr or "").splitlines()
    tail = "\n".join(lines[-25:]) or "(no probe output captured)"
    return [f"plugin contract check failed under node {node_bin}:\n{tail}"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", nargs="?", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument(
        "--static-only",
        action="store_true",
        help="Only validate the on-disk skill structure; skip the Node contract probe",
    )
    args = parser.parse_args()

    repo = args.repo.resolve()
    errors: list[str] = []

    expected = discover_expected_skills(repo)
    if not expected:
        print("ERROR: no skills found in plugins/", file=sys.stderr)
        return 1

    validate_skill_names(expected, errors)

    if args.static_only:
        print(f"found {len(expected)} skills with valid frontmatter (contract probe skipped)")
        if errors:
            print(f"\nFound {len(errors)} error(s):", file=sys.stderr)
            for error in errors:
                print(f"  - {error}", file=sys.stderr)
            return 1
        print("All OpenCode loadability checks passed (static)")
        return 0

    # Node is the runtime under test, not a provider client — it needs no CLI.
    node_bin = os.environ.get("NODE_BIN") or shutil.which("node")
    if node_bin is None:
        print(
            "ERROR: node not found in PATH; set NODE_BIN to override. "
            "`make check` already requires node.",
            file=sys.stderr,
        )
        return 1

    plugin_file = repo / PLUGIN_REL_PATH
    if not plugin_file.is_file():
        errors.append(f"plugin entrypoint missing: {PLUGIN_REL_PATH}")

    probe_failures = run_contract_probe(repo, node_bin, sorted(expected), args.timeout)
    errors.extend(probe_failures)

    if not probe_failures:
        print(
            f"OpenCode 2.x plugin contract holds for {PLUGIN_ID}: setup() registered "
            f"{len(expected)} skills matching plugins/ on disk; frontmatter valid"
        )

    if errors:
        print(f"\nFound {len(errors)} OpenCode loadability error(s):", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1

    print("All OpenCode loadability checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
