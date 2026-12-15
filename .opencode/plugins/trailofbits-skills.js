/**
 * Registers every `plugins/<plugin>/skills/<skill>` in this package as an OpenCode skill.
 * v2 contract constraint: default-exported `{ id, setup }`, Node builtins only — no package imports.
 */

import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
// This file lives at <root>/.opencode/plugins/, so the package root is two levels up.
const packageRoot = path.resolve(here, '../..');
const pluginsRoot = path.join(packageRoot, 'plugins');

function discoverSkillFiles() {
  const files = [];
  let pluginNames;
  try {
    pluginNames = fs.readdirSync(pluginsRoot);
  } catch {
    return files;
  }

  for (const plugin of pluginNames) {
    const skillsDir = path.join(pluginsRoot, plugin, 'skills');
    let skillNames;
    try {
      if (!fs.statSync(skillsDir).isDirectory()) continue;
      skillNames = fs.readdirSync(skillsDir);
    } catch {
      continue;
    }

    for (const name of skillNames) {
      const file = path.join(skillsDir, name, 'SKILL.md');
      try {
        if (!fs.statSync(file).isFile()) continue;
      } catch {
        continue;
      }
      files.push({ id: name, file });
    }
  }

  return files;
}

function stripQuotes(value) {
  value = value.trim();
  if (value.length >= 2 && ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'")))) {
    return value.slice(1, -1);
  }
  // Unquoted YAML: a " #" starts a trailing comment.
  const hash = value.search(/[ \t]#/);
  if (hash !== -1) value = value.slice(0, hash).trim();
  return value;
}

// Intentionally minimal: parses only the name/description keys this plugin registers (plain, quoted, or block scalar); not a general YAML reader.
function parseFrontmatter(text) {
  const match = /^---\r?\n([\s\S]*?)\r?\n---/.exec(text);
  if (!match) return { body: text };

  const lines = match[1].split(/\r?\n/);
  const result = { body: text.slice(match[0].length).trim() || text };

  for (const key of ['name', 'description']) {
    const idx = lines.findIndex((line) => line.startsWith(key + ':'));
    if (idx === -1) continue;

    let rest = lines[idx].slice(key.length + 1).trim();

    if (/^[>|][+-]?[0-9]*$/.test(rest)) {
      const bodyLines = [];
      for (let i = idx + 1; i < lines.length && (/^[ \t]/.test(lines[i]) || lines[i] === ''); i++) {
        bodyLines.push(lines[i].trim());
      }
      rest = bodyLines.filter(Boolean).join(' ');
    }

    const value = stripQuotes(rest);
    if (value) result[key] = value;
  }

  return result;
}

export default {
  id: 'trailofbits-skills',
  async setup(ctx) {
    const skills = [];

    for (const { id, file } of discoverSkillFiles()) {
      let text;
      try {
        text = fs.readFileSync(file, 'utf8');
      } catch {
        continue; // Unreadable skill: skip it rather than fail the whole plugin.
      }

      const meta = parseFrontmatter(text);
      skills.push({
        id,
        name: meta.name || id,
        description: meta.description || '',
        path: file,
        content: meta.body || text,
      });
    }

    if (skills.length === 0) {
      // A zero-skill load is exactly as broken as a failed import — surface it.
      throw new Error(`registered 0 skills under ${pluginsRoot}`);
    }

    await ctx.skill.transform((editor) => {
      for (const skill of skills) editor.add(skill);
    });

    // Best-effort signal for a user debugging why their skills are missing.
    // Verified on v2.5.1: plugin console output does NOT appear under
    // `opencode run --print-logs`, so the loadability gate must not rely on it.
    console.log(`[trailofbits-skills] registered ${skills.length} skills`);
  },
};
