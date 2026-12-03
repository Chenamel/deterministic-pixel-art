/**
 * Host face of the packaged deterministic-pixel-art Skill, plus the
 * `pixelArt` session projection that drives the companion UI.
 *
 * Two registrations, one package:
 *  1. `ctx.skills.registerProvider(...)` — the Skill itself (unchanged since
 *     0.2.0).
 *  2. `ctx.sessionProjections.register(pixelArtProjection)` — a host-side fold
 *     over this Session's event log. The browser face never subscribes to
 *     conversation events; it reads `props.useProjection('pixelArt')`.
 *
 * The projection registration is *optional*: it is mounted through
 * `ctx.inject(['sessionProjections'], …)` so a headless profile without the
 * projection registry still gets the Skill.
 *
 * @module dsh-skill-deterministic-pixel-art
 */

import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { BUNDLED_SKILL_RANK } from "@deepseek-ai/dsh-skill";
import { pixelArtLooseProjection, pixelArtProjection, PROJECTION_KEY } from "./projection.js";

const metadata = JSON.parse(
  await readFile(new URL("./generated/skill.json", import.meta.url), "utf8"),
);
const directory = new URL("./skills/deterministic-pixel-art/", import.meta.url);
const skillFile = new URL("SKILL.md", directory);
const resourceBase = { kind: "directory", path: fileURLToPath(directory) };
const candidate = {
  name: metadata.name,
  description: metadata.description,
  invocation: { modelInvocable: true, userInvocable: true },
  provider: "deterministic-pixel-art-bundle",
  source: "bundled",
  resourceBase,
  rank: BUNDLED_SKILL_RANK,
  locator: skillFile,
};

const provider = {
  name: candidate.provider,
  async list() {
    return [candidate];
  },
  async get(_candidate, options) {
    const raw = await readFile(skillFile, {
      encoding: "utf8",
      signal: options.signal,
    });
    const frontmatter = /^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/u.exec(raw);
    if (!frontmatter) throw new Error("Packaged Skill has no YAML frontmatter");
    return {
      name: candidate.name,
      description: candidate.description,
      invocation: candidate.invocation,
      provider: candidate.provider,
      source: candidate.source,
      resourceBase,
      content: raw.slice(frontmatter[0].length) +
        "\n\n## DSH runtime\n\n" +
        "Use Python 3.10+ and Pillow >=10.4,<13. If load_workspace_dependencies " +
        "is available, use it to select that environment; otherwise use an available " +
        "shell to check existing Python and Pillow, and report missing prerequisites. " +
        "Resolve scripts and references from this Skill's resource base. Keep editable " +
        "sources and PNG outputs in the workspace. Render the primary 1× PNG with the " +
        "documented command so its `--out` path is exact; if you render or replace that " +
        "PNG any other way, print exactly one stdout line " +
        "`[DPA_UI] {\"stage\":\"render\",\"primary\":\"<absolute path>\",\"size\":[w,h]}` " +
        "instead of writing any progress file. Inspect the finished PNG with an " +
        "available image-reading tool, or state when visual inspection is unavailable. " +
        "If present is available, use it to deliver the files; otherwise return their " +
        "absolute paths. Reading an image for inspection does not by itself prove " +
        "delivery to the user.\n",
    };
  },
};

export const name = "skill-deterministic-pixel-art";
export const inject = ["skills"];

function registerProjectionDefinitions(scope, definitions) {
  for (const definition of definitions) {
    try {
      const registration = scope.sessionProjections.register(definition);
      Promise.resolve(registration).catch((error) => {
        try {
          scope.logger?.warn?.(
            `[${PROJECTION_KEY}] registering '${definition.key}' failed: ${error?.message ?? error}`,
          );
        } catch {
          /* logging must never break the Skill */
        }
      });
    } catch (error) {
      try {
        scope.logger?.warn?.(
          `[${PROJECTION_KEY}] registering '${definition.key}' failed: ${error?.message ?? error}`,
        );
      } catch {
        /* logging must never break the Skill */
      }
    }
  }
}

/**
 * Register the Skill and, when the profile has a projection registry, the
 * `pixelArt` unit that feeds the companion UI.
 * @param ctx - registrant context carrying the Skill registry.
 * @returns when the Skill is registered (the projection mounts when available).
 */
export function apply(ctx) {
  ctx.skills.registerProvider(() => provider);

  ctx.inject(["sessionProjections"], (scope) => {
    registerProjectionDefinitions(scope, [pixelArtProjection, pixelArtLooseProjection]);
  });
}
