import assert from "node:assert/strict";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test from "node:test";

const packagePath = process.env.DSH_ADAPTER_PACKAGE;
if (!packagePath) throw new Error("Set DSH_ADAPTER_PACKAGE to an unpacked package");
const requirePackage = createRequire(join(packagePath, "package.json"));
const { Context } = await import(pathToFileURL(requirePackage.resolve("@deepseek-ai/cordis")));
const { SkillRegistry } = await import(
  pathToFileURL(requirePackage.resolve("@deepseek-ai/dsh-skill"))
);
const adapter = await import(pathToFileURL(join(packagePath, "index.js")));
const filesystem = await import(
  pathToFileURL(requirePackage.resolve("@deepseek-ai/dsh-skill-filesystem"))
);

test("packed compatibility metadata admits DSH prerelease versions", () => {
  const { satisfies } = requirePackage("semver");
  const manifest = requirePackage("./package.json");
  assert.equal(manifest.engines.node, ">=24.9.0");
  assert.equal(manifest.engines.dsh, "*");
  assert.equal(manifest.peerDependencies["@deepseek-ai/cordis"], "*");
  assert.equal(manifest.peerDependencies["@deepseek-ai/dsh-skill"], "*");

  const dshVersions = [
    "0.0.1-rc.1",
    "0.2.2-rc.5",
    "0.2.3-alpha.2",
    "0.2.3-rc.100",
    "1.0.0-alpha.1",
  ];
  for (const version of dshVersions) {
    assert.ok(satisfies(version, manifest.engines.dsh, { includePrerelease: true }), version);
  }

  assert.equal(satisfies("0.2.3-alpha.2", "*"), false);
});

test("packed host peer ranges include the published DSH tuples", () => {
  const { satisfies } = requirePackage("semver");
  const manifest = requirePackage("./package.json");
  const skill = requirePackage("@deepseek-ai/dsh-skill/package.json");
  assert.ok(
    satisfies(skill.version, manifest.peerDependencies["@deepseek-ai/dsh-skill"], {
      includePrerelease: true,
    }),
    skill.version,
  );

  const hostTuples = [
    ["0.2.2-rc.5", "4.1.0"],
    ["0.2.3-alpha.2", "4.2.0-alpha.1"],
  ];
  for (const [skillVersion, cordisVersion] of hostTuples) {
    assert.ok(
      satisfies(skillVersion, manifest.peerDependencies["@deepseek-ai/dsh-skill"], {
        includePrerelease: true,
      }),
      skillVersion,
    );
    assert.ok(
      satisfies(cordisVersion, manifest.peerDependencies["@deepseek-ai/cordis"], {
        includePrerelease: true,
      }),
      cordisVersion,
    );
  }
});

test("packed Skill loads, yields to a local definition, and disposes", async () => {
  const ctx = new Context();
  await ctx.plugin(SkillRegistry);
  const mounted = await ctx.plugin(adapter);
  try {
    const summaries = await ctx.skills.list();
    assert.equal(summaries.length, 1);
    assert.equal(summaries[0].name, "deterministic-pixel-art");
    assert.deepEqual(summaries[0].invocation, {
      modelInvocable: true,
      userInvocable: true,
    });
    const skill = await ctx.skills.get("deterministic-pixel-art");
    assert.equal(skill.resourceBase.kind, "directory");
    assert.equal(skill.resourceBase.path, join(packagePath, "skills/deterministic-pixel-art/"));
    const raw = await readFile(join(skill.resourceBase.path, "SKILL.md"), "utf8");
    assert.ok(skill.content.includes(raw.slice(raw.indexOf("# Deterministic Pixel Art"))));
    assert.ok((await readFile(join(skill.resourceBase.path, "references/formats.md"), "utf8")).length > 0);
    assert.ok((await readFile(join(skill.resourceBase.path, "scripts/pixel_art.py"), "utf8")).length > 0);

    const localRoot = join(process.cwd(), "local-skills");
    const localSkill = join(localRoot, "deterministic-pixel-art");
    await mkdir(localSkill, { recursive: true });
    await writeFile(join(localSkill, "SKILL.md"),
      "---\nname: deterministic-pixel-art\ndescription: Local replacement\n---\nLocal instructions\n",
    );
    const local = await ctx.plugin(filesystem, {
      includeDefaultRoots: false,
      customSkillDirs: [localRoot],
      dshHome: join(process.cwd(), "empty-dsh-home"),
      agentsHome: join(process.cwd(), "empty-agents-home"),
      watch: false,
    });
    assert.equal((await ctx.skills.get("deterministic-pixel-art")).content, "Local instructions");
    await local.dispose();
    assert.equal((await ctx.skills.get("deterministic-pixel-art")).provider, summaries[0].provider);
    await mounted.dispose();
    assert.deepEqual(await ctx.skills.list(), []);
  } finally {
    await ctx.fiber.dispose();
  }
});

test("packed projection ignores --help and -h toolkit invocations", async () => {
  const { applyEvent, initState, pixelArtProjection } = await import(
    pathToFileURL(join(packagePath, "projection.js"))
  );
  const fold = (events) => {
    let state = initState();
    for (const event of events) state = applyEvent(state, event);
    return pixelArtProjection.wire.view(state);
  };

  // Unarmed session running --help / -h must stay idle and unarmed.
  const helpOnly = fold([
    { seq: 1, type: "turn/start", data: { turn: 1 } },
    {
      seq: 2,
      type: "tool/call",
      data: {
        turn: 1,
        step: 1,
        callId: "c1",
        name: "pwsh",
        arguments: JSON.stringify({ command: "python -B pixel_art.py render --help" }),
      },
    },
    {
      seq: 3,
      type: "tool/result",
      data: { turn: 1, step: 1, message: { role: "tool", toolCallId: "c1", content: [{ type: "text", text: "usage: pixel_art.py render [-h]" }] } },
    },
    {
      seq: 4,
      type: "tool/call",
      data: {
        turn: 1,
        step: 2,
        callId: "c2",
        name: "pwsh",
        arguments: JSON.stringify({ command: "python -B asset_toolkit.py deliver -h" }),
      },
    },
    { seq: 5, type: "turn/end", data: { turn: 1, reason: { kind: "completed" } } },
  ]);
  assert.equal(helpOnly.armedBy, null);
  assert.equal(helpOnly.stage, "idle");
  assert.equal(helpOnly.renders, 0);
  assert.equal(helpOnly.percent, 0);

  // Armed session: --help does not count as render or deliver, while a real render in a second segment still counts once.
  const armed = fold([
    { seq: 1, type: "turn/start", data: { turn: 1 } },
    {
      seq: 2,
      type: "tool/call",
      data: { turn: 1, step: 1, callId: "s1", name: "skill", arguments: JSON.stringify({ name: "deterministic-pixel-art" }) },
    },
    {
      seq: 3,
      type: "tool/call",
      data: {
        turn: 1,
        step: 2,
        callId: "h1",
        name: "pwsh",
        arguments: JSON.stringify({
          command: "python -B pixel_art.py render --help\npython -B asset_toolkit.py deliver --help",
        }),
      },
    },
    {
      seq: 4,
      type: "tool/result",
      data: { turn: 1, step: 2, message: { role: "tool", toolCallId: "h1", content: [{ type: "text", text: "usage:" }] } },
    },
    {
      seq: 5,
      type: "tool/call",
      data: {
        turn: 1,
        step: 3,
        callId: "r1",
        name: "pwsh",
        arguments: JSON.stringify({
          command: "python -B pixel_art.py render --help; python -B pixel_art.py render --spec a.json --out a.png",
        }),
      },
    },
    {
      seq: 6,
      type: "tool/result",
      data: {
        turn: 1,
        step: 3,
        message: {
          role: "tool",
          toolCallId: "r1",
          content: [{ type: "text", text: JSON.stringify({ output: "D:\\work\\a.png", size: [16, 16] }) }],
        },
      },
    },
  ]);
  assert.equal(armed.armedBy, "skill-tool");
  assert.equal(armed.renders, 1);
  assert.equal(armed.stage, "rendering");
  assert.equal(armed.primary, "D:\\work\\a.png");
  assert.deepEqual(armed.size, [16, 16]);
});

test("packed projection preserves reference identity, view memoization, background results, and checkpoint validation", async () => {
  const { applyEvent, initState, pixelArtLooseProjection, pixelArtProjection } = await import(
    pathToFileURL(join(packagePath, "projection.js"))
  );

  // 1. Unarmed unrelated session keeps exact state and view references.
  for (const def of [pixelArtProjection, pixelArtLooseProjection]) {
    let state = def.init();
    const initView = def.wire.view(state);
    const s1 = def.apply(state, { seq: 1, type: "turn/start", data: { turn: 1 } });
    assert.equal(Object.is(s1, state), true);
    const s2 = def.apply(s1, {
      seq: 2,
      type: "tool/call",
      data: { turn: 1, step: 1, callId: "r1", name: "read", arguments: JSON.stringify({ file_path: "README.md" }) },
    });
    assert.equal(Object.is(s2, s1), true);
    const s3 = def.apply(s2, {
      seq: 3,
      type: "tool/call",
      data: { turn: 1, step: 1, callId: "sh1", name: "pwsh", arguments: JSON.stringify({ command: "git status" }) },
    });
    assert.equal(Object.is(def.wire.view(s3), initView), true);
    const s4 = def.apply(s3, {
      seq: 4,
      type: "tool/result",
      data: { turn: 1, step: 1, message: { role: "tool", toolCallId: "sh1", content: [{ type: "text", text: "started in background" }] } },
    });
    assert.equal(Object.is(def.wire.view(s4), initView), true);
    assert.equal(def.wire.view(s4).note, "");
    const s5 = def.apply(s4, { seq: 5, type: "turn/end", data: { turn: 1, reason: { kind: "completed" } } });
    assert.equal(Object.is(s5, s4), true);
  }

  // 2. Background launch in an armed turn is not mislabeled as error; real error note clears on next success.
  let armed = initState();
  for (const ev of [
    { seq: 1, type: "turn/start", data: { turn: 1 } },
    { seq: 2, type: "tool/call", data: { turn: 1, step: 1, callId: "sk", name: "skill", arguments: JSON.stringify({ name: "deterministic-pixel-art" }) } },
    { seq: 3, type: "tool/call", data: { turn: 1, step: 2, callId: "bg", name: "pwsh", arguments: JSON.stringify({ command: "echo hi", background: true }) } },
    { seq: 4, type: "tool/result", data: { turn: 1, step: 2, message: { role: "tool", toolCallId: "bg", content: [{ type: "text", text: "Command started in background" }] } } },
  ]) armed = applyEvent(armed, ev);
  assert.equal(pixelArtProjection.wire.view(armed).note, "");

  armed = applyEvent(armed, { seq: 5, type: "tool/call", data: { turn: 1, step: 3, callId: "bad", name: "pwsh", arguments: JSON.stringify({ command: "python make.py" }) } });
  armed = applyEvent(armed, { seq: 6, type: "tool/result", data: { turn: 1, step: 3, message: { role: "tool", toolCallId: "bad", isError: true, content: [{ type: "text", text: "[exit code: 1]" }] } } });
  assert.equal(pixelArtProjection.wire.view(armed).note, "上一步执行返回错误，等待自动修正");

  armed = applyEvent(armed, { seq: 7, type: "tool/call", data: { turn: 1, step: 4, callId: "ok", name: "pwsh", arguments: JSON.stringify({ command: "python -B pixel_art.py render --spec a.json --out a.png" }) } });
  armed = applyEvent(armed, { seq: 8, type: "tool/result", data: { turn: 1, step: 4, message: { role: "tool", toolCallId: "ok", content: [{ type: "text", text: JSON.stringify({ output: "D:\\ws\\a.png", size: [16, 16] }) }] } } });
  assert.equal(pixelArtProjection.wire.view(armed).note, "rendering the native 1× PNG");

  // 3. stateSchema parity rejects arrays and corrupted v=5 state before viewSchema runs.
  assert.throws(() => pixelArtProjection.stateSchema.parse([]));
  const validCheckpoint = JSON.parse(JSON.stringify(armed));
  assert.doesNotThrow(() => pixelArtProjection.stateSchema.parse(validCheckpoint));
  assert.throws(() => pixelArtProjection.stateSchema.parse({ ...validCheckpoint, stage: "bogus" }));
  assert.throws(() => pixelArtProjection.stateSchema.parse({ ...validCheckpoint, size: [-1, 16] }));
  assert.throws(() => pixelArtProjection.stateSchema.parse({ ...validCheckpoint, lastSeq: -5 }));
});

test("packed index mounts projections when sessionProjections service is present", async () => {
  const registered = [];
  const ctx = new Context();
  await ctx.plugin(SkillRegistry);
  ctx.provide("sessionProjections", {
    register(def) {
      registered.push(def.key);
      return { dispose: async () => {} };
    },
  });
  const mounted = await ctx.plugin(adapter);
  try {
    assert.deepEqual(registered, ["pixelArt", "pixelArtLoose"]);
  } finally {
    await mounted.dispose();
    await ctx.fiber.dispose();
  }
});

test("packed client retains async blobs and persists dismiss across revision updates within a turn", async () => {
  const source = await readFile(join(packagePath, "client.js"), "utf8");
  const extract = (name) => {
    const start = source.indexOf("function " + name + "(");
    const open = source.indexOf("{", start);
    let depth = 0;
    for (let i = open; i < source.length; i += 1) {
      if (source[i] === "{") depth += 1;
      if (source[i] === "}" && --depth === 0) return source.slice(start, i + 1);
    }
    throw new Error("missing " + name);
  };

  // Verify cache.retain() called before readBytes resolves protects the blob from evict().
  const readDims = new Function(extract("readPngDimensions") + "; return readPngDimensions;")();
  const makeCache = new Function("readPngDimensions", extract("createImageCache") + "; return createImageCache;")(readDims);
  const png = new Uint8Array(29);
  png.set([137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 0, 2, 0, 0, 0, 2]);
  const revoked = [];
  let createdCount = 0;
  const origCreate = URL.createObjectURL;
  const origRevoke = URL.revokeObjectURL;
  URL.createObjectURL = () => "blob:test-" + (++createdCount);
  URL.revokeObjectURL = (u) => revoked.push(u);
  try {
    let idx = 0;
    const cache = makeCache({
      remote: {
        workspaceFiles: {
          readBytes: async () => ({ ok: true, value: { data: png, version: String(++idx) } }),
        },
      },
    });
    // Retain first item BEFORE ensure/readBytes resolves.
    const releaseFirst = cache.retain("s1", "/first.png", "1");
    cache.ensure("s1", "/first.png", "1");
    await new Promise((r) => setTimeout(r, 10));
    // Fill > 32 entries to trigger evict(); /first.png must NOT be revoked while retained.
    for (let i = 2; i <= 35; i += 1) {
      cache.ensure("s1", "/other-" + i + ".png", String(i));
    }
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(revoked.includes("blob:test-1"), false);
    releaseFirst();
    cache.dispose();
  } finally {
    URL.createObjectURL = origCreate;
    URL.revokeObjectURL = origRevoke;
  }

  // Verify client loads cleanly, registers expected slots, shows spec progress before primary exists, and dismiss persists across revisions in a turn.
  let loaded = null;
  const origWindow = globalThis.window;
  globalThis.window = { __ModuleLoader__: { load(def) { loaded = def; } } };
  try {
    new Function("window", source)(globalThis.window);
    assert.equal(loaded.id, "dsh-skill-deterministic-pixel-art");
    const slots = [];
    const hookState = [];
    let hookIdx = 0;
    const fakeReact = {
      createElement: (type, props, ...children) => ({ type, props: props || {}, children }),
      useState: (init) => {
        const idx = hookIdx++;
        if (!(idx in hookState)) hookState[idx] = typeof init === "function" ? init() : init;
        return [hookState[idx], (val) => { hookState[idx] = typeof val === "function" ? val(hookState[idx]) : val; }];
      },
      useRef: (init) => {
        const idx = hookIdx++;
        if (!(idx in hookState)) hookState[idx] = { current: init };
        return hookState[idx];
      },
      useSyncExternalStore: (_sub, getSnap) => getSnap(),
      useEffect: (fn) => { fn(); },
    };
    const mod = loaded.factory((name) => {
      if (name === "react") return fakeReact;
      throw new Error("unexpected require: " + name);
    });
    const fakeCtx = {
      effect: () => () => {},
      on: () => {},
      slots: {
        inject: (_slot, fn) => fn(),
        register: (spec, comp) => { slots.push({ spec, comp }); return () => {}; },
      },
      sidebarRightTabs: { register: () => () => {} },
      sidebarRight: { openTabs: { subscribe: () => () => {}, getSnapshot: () => [] } },
      remote: { workspaceFiles: {} },
    };
    mod.apply(fakeCtx);
    const dock = slots.find((s) => s.spec.name === "conversation.input.dock").comp;
    const renderDock = (v) => {
      hookIdx = 0;
      return dock({ sessionId: "s1", useProjection: (k) => (k === "pixelArt" ? v : undefined), useResource: () => ({ status: "none" }) });
    };
    // Spec stage (working=true, primary=null) immediately shows progress pill; armed-only stays hidden.
    const armedOnly = { revision: 5, turn: 1, armedBy: "skill-tool", working: false, stage: "armed", percent: 0, renders: 0, primary: null, size: null, title: "", note: "", activeKey: null, assets: [], evidence: [], candidates: [] };
    assert.equal(renderDock(armedOnly), null);
    const specView = { ...armedOnly, revision: 8, working: true, stage: "spec", percent: 25, title: "potion", size: [16, 16], note: "生成规格：potion.json" };
    assert.ok(renderDock(specView) !== null);

    const view1 = { revision: 10, turn: 1, armedBy: "skill-tool", working: true, stage: "rendering", percent: 46, renders: 1, primary: "a.png", size: [16, 16], title: "a", note: "", activeKey: "a.png", assets: [], evidence: [], candidates: [] };
    const tree1 = renderDock(view1);
    assert.ok(tree1 !== null);
    const closeBtn = tree1.children[0].children.find((c) => c && c.props && c.props.className === "dpa-btn dpa-btn-close");
    closeBtn.props.onClick();
    // Next event advances revision within the same turn: pill must stay dismissed.
    assert.equal(renderDock({ ...view1, revision: 11, percent: 66, renders: 2 }), null);
    assert.equal(renderDock({ ...view1, revision: 12, working: false, stage: "done", percent: 100 }), null);
    // Next turn with activity: pill reappears.
    assert.ok(renderDock({ ...view1, revision: 20, turn: 2, stage: "rendering", percent: 46 }) !== null);
  } finally {
    globalThis.window = origWindow;
  }
});

test("packed projection resolves shell variables, stdout render reports, and spec JSON writes", async () => {
  const { applyEvent, initState, pixelArtProjection } = await import(
    pathToFileURL(join(packagePath, "projection.js"))
  );

  let state = initState();
  // Unarmed write of a spec JSON must NOT arm or show progress.
  state = applyEvent(state, {
    seq: 1,
    type: "tool/call",
    data: {
      turn: 1,
      step: 1,
      callId: "w0",
      name: "write",
      arguments: JSON.stringify({
        file_path: "D:\\ws\\potion.json",
        content: JSON.stringify({ version: 1, kind: "grid", size: [16, 16], rows: ["."], palette: { ".": null } }),
      }),
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).armedBy, null);
  assert.equal(pixelArtProjection.wire.view(state).stage, "idle");

  // Armed session: variable-assigned --help is ignored; spec JSON enters stage='spec' (25%);
  // variable-assigned render and inspect are both recognized.
  state = applyEvent(state, {
    seq: 2,
    type: "tool/call",
    data: { turn: 1, step: 1, callId: "sk", name: "skill", arguments: JSON.stringify({ name: "deterministic-pixel-art" }) },
  });
  state = applyEvent(state, {
    seq: 3,
    type: "tool/call",
    data: {
      turn: 1,
      step: 2,
      callId: "h1",
      name: "pwsh",
      arguments: JSON.stringify({
        command: '$s="C:\\skill\\scripts\\pixel_art.py"; python -B $s render --help',
      }),
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).stage, "armed");
  assert.equal(pixelArtProjection.wire.view(state).renders, 0);

  // Unrelated package.json write inside armed session stays armed.
  state = applyEvent(state, {
    seq: 4,
    type: "tool/call",
    data: {
      turn: 1,
      step: 2,
      callId: "pkg",
      name: "write",
      arguments: JSON.stringify({ file_path: "D:\\ws\\package.json", content: '{"name":"demo"}' }),
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).stage, "armed");

  // Writing grid spec JSON immediately enters stage='spec', 25%, working=true.
  state = applyEvent(state, {
    seq: 5,
    type: "tool/call",
    data: {
      turn: 1,
      step: 3,
      callId: "sp1",
      name: "write",
      arguments: JSON.stringify({
        file_path: "D:\\ws\\potion-test\\potion.json",
        content: JSON.stringify({ version: 1, kind: "grid", size: [16, 16], rows: [".."], palette: { ".": null } }),
      }),
    },
  });
  const specView = pixelArtProjection.wire.view(state);
  assert.equal(specView.stage, "spec");
  assert.equal(specView.working, true);
  assert.equal(specView.percent, 25);
  assert.equal(specView.title, "potion");
  assert.deepEqual(specView.size, [16, 16]);

  // Variable-assigned render command advances to 46% and promotes primary from stdout report.
  state = applyEvent(state, {
    seq: 6,
    type: "tool/call",
    data: {
      turn: 1,
      step: 4,
      callId: "r1",
      name: "pwsh",
      arguments: JSON.stringify({
        command: '$s="C:\\skill\\scripts\\pixel_art.py"; python -B $s render --spec potion-test/potion.json --out potion-test/potion.png --preview potion-test/potion-8x.png --scale 8',
      }),
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).stage, "rendering");
  assert.equal(pixelArtProjection.wire.view(state).renders, 1);
  assert.equal(pixelArtProjection.wire.view(state).percent, 46);

  state = applyEvent(state, {
    seq: 7,
    type: "tool/result",
    data: {
      turn: 1,
      step: 4,
      message: {
        role: "tool",
        toolCallId: "r1",
        content: [{ type: "text", text: JSON.stringify({ output: "D:\\ws\\potion-test\\potion.png", size: [16, 16], rgba_sha256: "a".repeat(64) }) }],
      },
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).primary, "D:\\ws\\potion-test\\potion.png");

  // Variable-assigned inspect command advances to inspecting (72%).
  state = applyEvent(state, {
    seq: 8,
    type: "tool/call",
    data: {
      turn: 1,
      step: 5,
      callId: "i1",
      name: "pwsh",
      arguments: JSON.stringify({
        command: '$s="C:\\skill\\scripts\\pixel_art.py"; python -B $s inspect --image potion-test/potion.png --grid',
      }),
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).stage, "inspecting");
  assert.equal(pixelArtProjection.wire.view(state).percent, 72);

  // Non-standard wrapper command still recovers render via authoritative stdout JSON report.
  state = applyEvent(state, {
    seq: 9,
    type: "tool/call",
    data: {
      turn: 1,
      step: 6,
      callId: "w2",
      name: "pwsh",
      arguments: JSON.stringify({
        command: '$p = Join-Path $dir "pixel_art.py"; & python -B $p render --spec potion.json --out potion-v2.png',
      }),
    },
  });
  state = applyEvent(state, {
    seq: 10,
    type: "tool/result",
    data: {
      turn: 1,
      step: 6,
      message: {
        role: "tool",
        toolCallId: "w2",
        content: [{ type: "text", text: JSON.stringify({ output: "D:\\ws\\potion-test\\potion-v2.png", size: [16, 16], rgba_sha256: "b".repeat(64) }) }],
      },
    },
  });
  const afterFallback = pixelArtProjection.wire.view(state);
  assert.equal(afterFallback.renders, 2);
  assert.equal(afterFallback.primary, "D:\\ws\\potion-test\\potion-v2.png");
});

test("packed projection tracks patch-grid spec writes, --render-out, and ignores patch-grid --help", async () => {
  const { applyEvent, initState, pixelArtProjection } = await import(
    pathToFileURL(join(packagePath, "projection.js"))
  );

  let state = initState();
  state = applyEvent(state, { seq: 1, type: "turn/start", data: { turn: 1 } });
  state = applyEvent(state, {
    seq: 2,
    type: "tool/call",
    data: { turn: 1, step: 1, callId: "s1", name: "skill", arguments: JSON.stringify({ name: "deterministic-pixel-art" }) },
  });
  state = applyEvent(state, {
    seq: 3,
    type: "tool/call",
    data: {
      turn: 1,
      step: 2,
      callId: "w1",
      name: "write",
      arguments: JSON.stringify({
        file_path: "D:\\ws\\chest\\patch.json",
        content: JSON.stringify({ palette_add: { C: "4CE8FF" }, region_edits: [{ x: 12, y: 14, rows: ["CC"] }] }),
      }),
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).stage, "spec");
  assert.equal(pixelArtProjection.wire.view(state).percent, 25);

  // patch-grid --help must be ignored
  state = applyEvent(state, {
    seq: 4,
    type: "tool/call",
    data: { turn: 1, step: 3, callId: "h1", name: "pwsh", arguments: JSON.stringify({ command: "python -B scripts/pixel_art.py patch-grid --help" }) },
  });
  assert.equal(pixelArtProjection.wire.view(state).renders, 0);

  // patch-grid with --render-out promotes primary and advances to rendering
  state = applyEvent(state, {
    seq: 5,
    type: "tool/call",
    data: {
      turn: 1,
      step: 4,
      callId: "pg1",
      name: "pwsh",
      arguments: JSON.stringify({
        command: "python -B scripts/pixel_art.py patch-grid --spec chest.json --patch patch.json --allow-region 12 14 8 8 --out chest-edited.json --render-out chest-edited.png --preview chest-edited-6x.png",
      }),
    },
  });
  assert.equal(pixelArtProjection.wire.view(state).stage, "rendering");
  assert.equal(pixelArtProjection.wire.view(state).renders, 1);

  state = applyEvent(state, {
    seq: 6,
    type: "tool/result",
    data: {
      turn: 1,
      step: 4,
      message: {
        role: "tool",
        toolCallId: "pg1",
        content: [{ type: "text", text: JSON.stringify({ status: "ok", output: "D:\\ws\\chest\\chest-edited.json", render_output: "D:\\ws\\chest\\chest-edited.png", size: [32, 32], rgba_sha256: "c".repeat(64) }) }],
      },
    },
  });
  const afterPatch = pixelArtProjection.wire.view(state);
  assert.equal(afterPatch.renders, 1);
  assert.equal(afterPatch.primary, "D:\\ws\\chest\\chest-edited.png");
});
