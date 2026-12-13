/* dsh-skill-deterministic-pixel-art -- browser face.
 *
 * Loaded by DSH through `package.json` exports["./client"] and `dsh.client`.
 * Compatible with DSH 0.2.2-rc.5+ and 0.2.3-alpha.x (`window.__ModuleLoader__.load`).
 *
 * Architecture (changed in 0.2.0):
 *   The trigger and the progress fold live on the HOST, inside the `pixelArt`
 *   session projection (`./projection.js`). This file subscribes to nothing:
 *   every session-scoped slot receives `props.useProjection`, so the UI is a
 *   pure render of one host-computed, schema-validated value.
 *   Consequences: no event reducer here, no client-side keyword heuristics, no
 *   progress file in the workspace, and reopening a Session (or restarting DSH)
 *   restores the exact same panel because the projection re-folds the log.
 *
 * Every registration is fail-soft so a browser-side mismatch can never affect
 * the Skill host face.
 */
window.__ModuleLoader__.load({
  id: "dsh-skill-deterministic-pixel-art",
  factory: (require) => {
    var module = { exports: {} };
    var exports = module.exports;
    Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" });

    const React = require("react");
    const h = React.createElement;

    const PKG_ID = "dsh-skill-deterministic-pixel-art";
    const SKILL_NAME = "deterministic-pixel-art";
    const PROJECTION_KEY = "pixelArt";
    const LOOSE_PROJECTION_KEY = "pixelArtLoose";
    const DOCK_SLOT_ID = PKG_ID + "/dock";
    const TAB_ID = PKG_ID + "/inspector";
    const TAB_KIND = "pixel-art-preview";
    const SETTINGS_ROW_ID = PKG_ID + "/settings";
    const RESOURCE_PREFIX = "dsh-resource://pixel-art/session/";
    const STYLE_ATTR = "data-dsh-skill-deterministic-pixel-art";
    const PREFS_KEY = PKG_ID + ":ui-prefs-v2";

    const NONE = { status: "none", value: undefined };
    const EMPTY_SOURCE = { subscribe: () => () => {}, getSnapshot: () => null };

    // Surfaces mirror DSH's own docks (conversation/skeleton/TodoPanel.module.css)
    // so the row reads as part of the composer stack instead of a foreign card.
    const CSS_TEXT = `
.dpa-pill{box-sizing:border-box;flex:none;overflow:hidden;margin:0 auto;
  width:calc(100% - var(--dsh-composer-side-clearance,0px) - var(--dsh-composer-side-clearance,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px));
  max-width:calc(var(--dsh-composer-card-max-width,100%) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px));
  border:0;border-radius:var(--dsw-radius-lg,10px);background:var(--dsw-specific-menu,var(--dsw-alias-bg-layer-2,rgba(128,128,128,.08)));
  --dsw-elevation-stroke-color:var(--dsw-alias-border-l1);box-shadow:var(--dsw-elevation-panel,0 1px 2px rgba(0,0,0,.12));
  backdrop-filter:var(--dsw-menu-backdrop-filter);
  display:flex;align-items:center;gap:10px;padding:5px 10px;min-height:34px;box-sizing:border-box;
  color:var(--dsw-alias-label-primary,inherit);font-size:13px;line-height:20px}
.dpa-thumb{width:22px;height:22px;flex:none;border-radius:5px;object-fit:contain;
  background:repeating-conic-gradient(rgba(128,128,128,.18) 0% 25%,transparent 0% 50%) 50%/8px 8px;
  image-rendering:pixelated;image-rendering:crisp-edges;box-shadow:inset 0 0 0 1px var(--dsw-alias-border-subtle,rgba(128,128,128,.28))}
.dpa-dot{width:7px;height:7px;flex:none;border-radius:999px;background:var(--dsw-alias-accent-primary,#3b82f6)}
.dpa-dot-idle{background:var(--dsw-alias-label-tertiary,rgba(128,128,128,.7))}
.dpa-dot-done{background:var(--dsw-alias-state-success-primary,#15803d)}
.dpa-dot-warn{background:var(--dsw-alias-state-warning-primary,#b45309)}
.dpa-title{flex:0 1 auto;min-width:48px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:160px}
.dpa-meta{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;line-height:20px;color:var(--dsw-alias-label-tertiary,inherit)}
.dpa-spacer{flex:1 1 auto;min-width:4px}
.dpa-bar{width:72px;height:4px;flex:none;border-radius:999px;background:var(--dsw-alias-bg-layer-3,rgba(128,128,128,.22));overflow:hidden}
.dpa-bar>span{display:block;height:100%;background:var(--dsw-alias-accent-primary,currentColor);transition:width .16s ease}
.dpa-badge{flex:none;padding:1px 6px;border-radius:999px;font-size:11px;line-height:16px;white-space:nowrap;border:1px solid var(--dsw-alias-border-subtle,rgba(128,128,128,.24))}
.dpa-badge-ok{color:var(--dsw-alias-state-success-primary,#15803d)}
.dpa-badge-warn{color:var(--dsw-alias-state-warning-primary,#b45309)}
.dpa-btn{flex:none;padding:2px 8px;border-radius:6px;border:1px solid var(--dsw-alias-border-subtle,rgba(128,128,128,.3));background:var(--dsw-alias-bg-layer-1,transparent);color:var(--dsw-alias-label-primary,inherit);font-size:11px;line-height:16px;cursor:pointer}
.dpa-btn:hover{background:var(--dsw-alias-interactive-bg-hover,rgba(128,128,128,.14))}
.dpa-btn-active{border-color:var(--dsw-alias-accent-primary,currentColor);font-weight:600}
.dpa-btn-close{padding:2px 6px;opacity:.72}
.dpa-btn-close:hover{opacity:1}
.dpa-drawer{box-sizing:border-box;display:grid;grid-template-rows:0fr;margin:0 auto;opacity:0;transform:translateY(4px);visibility:hidden;pointer-events:none;
  width:calc(100% - var(--dsh-composer-side-clearance,0px) - var(--dsh-composer-side-clearance,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px));
  max-width:calc(var(--dsh-composer-card-max-width,100%) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px) - var(--dsh-composer-dock-inset,0px));
  border:0;border-radius:var(--dsw-radius-lg,10px);background:var(--dsw-specific-menu,var(--dsw-alias-bg-layer-2,rgba(128,128,128,.08)));
  --dsw-elevation-stroke-color:var(--dsw-alias-border-l1);box-shadow:none;backdrop-filter:var(--dsw-menu-backdrop-filter);
  transition:grid-template-rows .24s cubic-bezier(.22,1,.36,1),margin-top .24s cubic-bezier(.22,1,.36,1),opacity .2s ease,transform .24s cubic-bezier(.22,1,.36,1),box-shadow .24s ease,visibility 0s linear .24s}
.dpa-drawer-open{grid-template-rows:1fr;margin:6px auto 0;opacity:1;transform:translateY(0);visibility:visible;pointer-events:auto;
  box-shadow:var(--dsw-elevation-panel,0 1px 2px rgba(0,0,0,.12));
  transition:grid-template-rows .24s cubic-bezier(.22,1,.36,1),margin-top .24s cubic-bezier(.22,1,.36,1),opacity .2s ease,transform .24s cubic-bezier(.22,1,.36,1),box-shadow .24s ease,visibility 0s}
.dpa-drawer-inner{min-height:0;overflow:hidden}
.dpa-drawer-scroll{max-height:380px;overflow:auto;scroll-behavior:smooth}
.dpa-pane{display:flex;flex-direction:column;gap:8px;padding:10px 12px;box-sizing:border-box;color:var(--dsw-alias-label-primary,inherit);font-size:12px}
.dpa-pane-full{height:100%;min-height:0;overflow:hidden}
.dpa-pane-inline{height:auto}
.dpa-toolbar{display:flex;align-items:center;flex-wrap:wrap;gap:6px;min-width:0;flex:none}
.dpa-stage{position:relative;display:flex;align-items:center;justify-content:center;border-radius:8px;border:1px solid var(--dsw-alias-border-subtle,rgba(128,128,128,.24));overflow:hidden;user-select:none;touch-action:none}
.dpa-stage-full{flex:1 1 0;min-height:140px}
.dpa-stage-inline{height:220px;min-height:180px;flex:none}
.dpa-stage-grab{cursor:grab}
.dpa-stage-grabbing{cursor:grabbing}
.dpa-stage-pin{cursor:crosshair}
.dpa-pin-box{position:absolute;pointer-events:none;box-sizing:border-box;border:2px dashed #38bdf8;background:rgba(56,189,248,.16);box-shadow:0 0 0 1px rgba(0,0,0,.55)}
.dpa-pin-bar{display:flex;align-items:center;flex-wrap:wrap;gap:6px;padding:5px 8px;border-radius:7px;border:1px solid var(--dsw-alias-border-subtle,rgba(128,128,128,.24));background:var(--dsw-alias-bg-layer-2,rgba(128,128,128,.08));font-size:11px}
.dpa-stage-checker{background:repeating-conic-gradient(rgba(128,128,128,.16) 0% 25%,transparent 0% 50%) 50%/12px 12px}
.dpa-stage-dark{background:#181a1f}
.dpa-stage-light{background:#f5f6f8}
.dpa-canvas-wrap{position:relative;flex:none;will-change:transform}
.dpa-pixel-img{display:block;flex:none;image-rendering:pixelated;image-rendering:crisp-edges}
.dpa-grid-overlay{position:absolute;inset:0;pointer-events:none}
.dpa-hl-canvas{position:absolute;inset:0;pointer-events:none;image-rendering:pixelated;image-rendering:crisp-edges}
.dpa-reticle{position:absolute;pointer-events:none;box-sizing:border-box;border:1px solid rgba(255,255,255,.92);box-shadow:0 0 0 1px rgba(0,0,0,.65)}
.dpa-mini{position:absolute;right:10px;bottom:10px;display:flex;flex-direction:column;align-items:center;gap:3px;padding:6px 8px;border-radius:8px;background:var(--dsw-specific-menu,rgba(24,24,28,.85));box-shadow:var(--dsw-elevation-panel,0 2px 8px rgba(0,0,0,.18));backdrop-filter:var(--dsw-menu-backdrop-filter);pointer-events:none}
.dpa-mini-box{display:flex;align-items:center;justify-content:center;padding:4px;border-radius:5px;border:1px solid var(--dsw-alias-border-subtle,rgba(128,128,128,.25));background:repeating-conic-gradient(rgba(128,128,128,.16) 0% 25%,transparent 0% 50%) 50%/8px 8px}
.dpa-mini-label{font-size:10px;line-height:1.2;color:var(--dsw-alias-label-secondary,rgba(255,255,255,.8))}
.dpa-footer{flex:none;display:flex;flex-direction:column;gap:6px;padding-top:2px;min-width:0}
.dpa-hud{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;font-size:11px;line-height:1.4;color:var(--dsw-alias-label-secondary,inherit)}
.dpa-palette{display:flex;flex-wrap:wrap;gap:4px;align-items:center}
.dpa-swatch{width:18px;height:18px;border-radius:4px;border:1px solid var(--dsw-alias-border-subtle,rgba(128,128,128,.35));cursor:pointer;padding:0;flex:none}
.dpa-swatch-active{outline:2px solid var(--dsw-alias-accent-primary,#3b82f6);outline-offset:1px}
.dpa-details-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:11px;color:var(--dsw-alias-label-tertiary,inherit)}
.dpa-collapse{display:grid;grid-template-rows:0fr;opacity:0;transform:translateY(-3px);visibility:hidden;pointer-events:none;
  transition:grid-template-rows .22s cubic-bezier(.22,1,.36,1),opacity .18s ease,transform .22s cubic-bezier(.22,1,.36,1),visibility 0s linear .22s}
.dpa-collapse-open{grid-template-rows:1fr;opacity:1;transform:translateY(0);visibility:visible;pointer-events:auto;
  transition:grid-template-rows .22s cubic-bezier(.22,1,.36,1),opacity .18s ease,transform .22s cubic-bezier(.22,1,.36,1),visibility 0s}
.dpa-collapse-inner{min-height:0;overflow:hidden}
.dpa-chev{display:inline-block;margin-left:3px;transition:transform .22s cubic-bezier(.22,1,.36,1)}
.dpa-chev-open{transform:rotate(180deg)}
.dpa-details-box{display:flex;flex-direction:column;gap:4px;margin-top:4px;padding:8px 10px;border-radius:7px;border:1px solid var(--dsw-alias-border-subtle,rgba(128,128,128,.22));background:var(--dsw-alias-bg-layer-2,rgba(128,128,128,.08));max-height:140px;overflow:auto}
.dpa-details-hint{font-size:11px;line-height:1.45;color:var(--dsw-alias-label-tertiary,inherit)}
.dpa-copyable{cursor:pointer;text-decoration:underline dotted;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dpa-empty{padding:16px 12px;border-radius:8px;border:1px dashed var(--dsw-alias-border-subtle,rgba(128,128,128,.3));color:var(--dsw-alias-label-secondary,inherit);line-height:1.6}
.dpa-evidence{display:flex;flex-direction:column;gap:2px;font-size:11px;color:var(--dsw-alias-label-tertiary,inherit)}
.dpa-evidence code{font-size:11px}
.dpa-set-row{display:flex;flex-direction:column;gap:8px;padding:8px 0;color:var(--dsw-alias-label-primary,inherit)}
.dpa-set-title{font-size:13px;font-weight:600}
.dpa-set-desc{font-size:12px;line-height:1.55;color:var(--dsw-alias-label-secondary,inherit)}
.dpa-set-line{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
@media (prefers-reduced-motion:reduce){.dpa-drawer,.dpa-drawer-open,.dpa-collapse,.dpa-collapse-open,.dpa-chev{transition:none}}
`;

    // -----------------------------------------------------------------------
    // Helpers
    // -----------------------------------------------------------------------

    function safeJsonParse(text) {
      try {
        return JSON.parse(text);
      } catch {
        return null;
      }
    }

    function normPath(p) {
      return String(p || "").replace(/\\/g, "/");
    }

    function basenameOf(path) {
      const n = normPath(path);
      return n.slice(n.lastIndexOf("/") + 1);
    }

    function isAbsPath(p) {
      return /^[a-zA-Z]:[\\/]|^\//u.test(String(p || ""));
    }

    function encodeSegments(pathStr) {
      return pathStr.split("/").map((seg) => encodeURIComponent(seg)).join("/");
    }

    /** `dsh-resource://file/session/<sid>/<per-segment encoded path>` (Windows-safe). */
    function fileAddress(sessionId, relOrAbs) {
      if (!sessionId || !relOrAbs) return "";
      const sid = encodeURIComponent(String(sessionId));
      const n = normPath(relOrAbs);
      try { encodeURIComponent(n); } catch { return ""; }
      if (isAbsPath(n)) return "dsh-resource://file/session/" + sid + "/" + encodeSegments(n);
      return (
        "dsh-resource://file/session/" +
        sid +
        "/" +
        encodeSegments(n.replace(/^(?:\.\/)+/u, "").replace(/^\/+/u, ""))
      );
    }

    function readPngDimensions(bytes) {
      if (!bytes || bytes.length < 29) return null;
      const sig = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
      for (let i = 0; i < 8; i += 1) if (bytes[i] !== sig[i]) return null;
      if (bytes[8] !== 0 || bytes[9] !== 0 || bytes[10] !== 0 || bytes[11] !== 13 || bytes[12] !== 0x49 || bytes[13] !== 0x48 || bytes[14] !== 0x44 || bytes[15] !== 0x52) return null;
      const u32 = (o) => bytes[o] * 0x1000000 + (bytes[o + 1] << 16) + (bytes[o + 2] << 8) + bytes[o + 3];
      const width = u32(16), height = u32(20);
      return width > 0 && height > 0 && width <= 8192 && height <= 8192 && width * height <= 16777216 ? { width, height } : null;
    }

    const STAGE_LABEL = {
      idle: "待命",
      armed: "已加载 Skill",
      spec: "生成规格",
      rendering: "正在渲染",
      revising: "自动改稿中",
      inspecting: "AI 审图中",
      delivering: "交付校验中",
      rebuilding: "重建校验中",
      delivered: "已交付",
      done: "已完成",
      aborted: "已中止",
      cancelled: "已取消",
      error: "执行出错",
    };

    const ARMED_BY_LABEL = {
      "skill-tool": "模型调用 skill 工具",
      "skill-invocation": "用户 /" + SKILL_NAME,
      "skill-cli": "Skill 工具链执行",
      "script-fingerprint": "手写小画布像素脚本（宽松档）",
      marker: "[DPA_UI] 标记",
    };

    function stageLabel(stage) {
      return STAGE_LABEL[stage] || stage || "进行中";
    }

    function dotClass(view) {
      if (["aborted", "cancelled", "error"].includes(view.stage)) return "dpa-dot dpa-dot-warn";
      if (view.stage === "done" || view.stage === "delivered") return "dpa-dot dpa-dot-done";
      if (view.working) return "dpa-dot";
      return "dpa-dot dpa-dot-idle";
    }

    const FINE_ZOOMS = [1, 2, 3, 4, 6, 8, 10, 12, 16, 20, 24, 32];
    const COARSE_ZOOMS = [1, 2, 4, 8, 16, 32];

    function maxZoomFor(w, h) {
      const m = Math.max(w || 16, h || 16);
      return Math.max(1, Math.min(32, Math.floor(2048 / m)));
    }

    function computeFitZoom(w, h, boxW, boxH) {
      if (!w || !h) return 1;
      const bw = boxW > 40 ? boxW - 24 : 300;
      const bh = boxH > 40 ? boxH - 24 : 280;
      const maxZ = maxZoomFor(w, h);
      const raw = Math.floor(Math.min(bw / w, bh / h));
      const cap = Math.max(1, Math.min(maxZ, raw));
      let best = 1;
      for (const z of FINE_ZOOMS) if (z <= cap) best = z;
      return best;
    }

    function stepZoom(cur, dir, coarse, w, h) {
      const ladder = coarse ? COARSE_ZOOMS : FINE_ZOOMS;
      const maxZ = maxZoomFor(w, h);
      if (dir > 0) {
        for (const z of ladder) if (z > cur && z <= maxZ) return z;
        return Math.min(maxZ, Math.max(1, cur));
      }
      for (let i = ladder.length - 1; i >= 0; i -= 1) {
        if (ladder[i] < cur && ladder[i] <= maxZ) return ladder[i];
      }
      return 1;
    }

    function toHexByte(n) {
      return Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");
    }

    function rgbToHex(r, g, b) {
      return ("#" + toHexByte(r) + toHexByte(g) + toHexByte(b)).toUpperCase();
    }

    function analyzeImageElement(img) {
      try {
        if (!img || typeof document === "undefined") return null;
        const w = img.naturalWidth || 0;
        const h = img.naturalHeight || 0;
        if (w <= 0 || h <= 0 || w * h > 262144) return null;
        const canvas = document.createElement("canvas");
        if (!canvas || typeof canvas.getContext !== "function") return null;
        canvas.width = w;
        canvas.height = h;
        const c2 = canvas.getContext("2d");
        if (!c2) return null;
        c2.clearRect(0, 0, w, h);
        c2.drawImage(img, 0, 0, w, h);
        const pixels = c2.getImageData(0, 0, w, h).data;
        let opaqueCount = 0;
        let isolated4 = 0;
        const counts = new Map();
        const isOpaque = (x, y) => x >= 0 && x < w && y >= 0 && y < h && pixels[(y * w + x) * 4 + 3] > 0;
        for (let y = 0; y < h; y += 1) {
          for (let x = 0; x < w; x += 1) {
            const idx = (y * w + x) * 4;
            const a = pixels[idx + 3];
            if (a === 0) continue;
            opaqueCount += 1;
            if (!isOpaque(x - 1, y) && !isOpaque(x + 1, y) && !isOpaque(x, y - 1) && !isOpaque(x, y + 1)) {
              isolated4 += 1;
            }
            const hex = rgbToHex(pixels[idx], pixels[idx + 1], pixels[idx + 2]);
            const prev = counts.get(hex);
            if (prev) prev.count += 1;
            else counts.set(hex, { hex, r: pixels[idx], g: pixels[idx + 1], b: pixels[idx + 2], count: 1 });
          }
        }
        const sorted = [...counts.values()].sort((a, b) => b.count - a.count);
        const palette = sorted.slice(0, 32).map((entry) => ({
          ...entry,
          pct: opaqueCount > 0 ? Math.round((entry.count / opaqueCount) * 100) : 0,
        }));
        return {
          w,
          h,
          pixels,
          opaqueCount,
          opaquePct: Math.round((opaqueCount / (w * h)) * 100),
          isolated4,
          colorCount: sorted.length,
          palette,
        };
      } catch {
        return null;
      }
    }

    function copyToClipboard(text) {
      try {
        if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          return navigator.clipboard.writeText(String(text));
        }
      } catch {
        return Promise.reject(new Error("clipboard unavailable"));
      }
      return Promise.reject(new Error("clipboard unavailable"));
    }

    function stripExtension(p) {
      const s = String(p || "");
      const slash = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
      const dot = s.lastIndexOf(".");
      return dot > slash + 1 ? s.slice(0, dot) : s;
    }

    function quoteShellPath(p) {
      const s = String(p || "");
      return '"' + s.replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
    }

    function formatDpaPinPrompt({ primary, region, pixel, color }) {
      const asset = primary ? String(primary) : "asset.png";
      const payload = { asset };
      if (region && region.w > 0 && region.h > 0) {
        payload.region = [region.x, region.y, region.w, region.h];
      }
      if (pixel && Number.isInteger(pixel.x) && Number.isInteger(pixel.y)) {
        payload.pixel = [pixel.x, pixel.y];
      }
      if (color && color !== "透明") {
        payload.color = String(color).toUpperCase();
      }
      const lines = ["[DPA_PIN] " + JSON.stringify(payload)];
      const basePath = stripExtension(asset);
      const specGuess = basePath + ".json";
      const outSpec = basePath + "-edited.json";
      if (payload.region) {
        const [x, y, w, h] = payload.region;
        lines.push("请仅修改 `" + asset + "` 框选区域 (x=" + x + ", y=" + y + ", w=" + w + ", h=" + h + ")，保持框外像素零改动。");
        lines.push(
          "python -B scripts/pixel_art.py patch-grid --spec " +
            quoteShellPath(specGuess) +
            " --patch patch.json --allow-region " +
            x + " " + y + " " + w + " " + h +
            " --out " + quoteShellPath(outSpec) + " --render-out " + quoteShellPath(asset) + " --force",
        );
      } else if (payload.pixel || payload.color) {
        const parts = [];
        if (payload.pixel) parts.push("像素 (" + payload.pixel[0] + ", " + payload.pixel[1] + ")");
        if (payload.color) parts.push("色值 " + payload.color);
        lines.push("请基于 `" + asset + "` 的 " + parts.join(" / ") + " 进行局部调整，保持无关像素不变。");
        if (payload.pixel) {
          lines.push(
            "python -B scripts/pixel_art.py patch-grid --spec " +
              quoteShellPath(specGuess) +
              " --patch patch.json --allow-region " +
              payload.pixel[0] + " " + payload.pixel[1] + " 1 1" +
              " --out " + quoteShellPath(outSpec) + " --render-out " + quoteShellPath(asset) + " --force",
          );
        }
      }
      return lines.join("\n");
    }

    function useRefSafe(init) {
      if (typeof React.useRef === "function") return React.useRef(init);
      return { current: init };
    }

    function useExternalSource(source) {
      const observable = source && typeof source.subscribe === "function" && typeof source.getSnapshot === "function"
        ? source
        : EMPTY_SOURCE;
      if (typeof React.useSyncExternalStore === "function") {
        return React.useSyncExternalStore(observable.subscribe, observable.getSnapshot, observable.getSnapshot);
      }
      const [, setTick] = React.useState(0);
      React.useEffect(() => observable.subscribe(() => setTick((n) => n + 1)), [observable]);
      return observable.getSnapshot();
    }

    /** Both host-computed values; `undefined` means the capability is absent. */
    function useView(props, tier) {
      const read = props && props.useProjection;
      // Two keyed hooks, each called unconditionally with a constant key
      // (Rules of Hooks), then one is selected.
      const strict = typeof read === "function" ? read(PROJECTION_KEY) : undefined;
      const loose = typeof read === "function" ? read(LOOSE_PROJECTION_KEY) : undefined;
      const value = tier === "loose" ? (loose || strict) : strict;
      return value && typeof value === "object" ? value : null;
    }

    // -----------------------------------------------------------------------
    // PNG byte cache (the projection names the path; the bytes come from the
    // workspace-files remote, so zoomed previews are always fetched fresh)
    // -----------------------------------------------------------------------

    function createImageCache(ctx) {
      const listeners = new Set();
      const entries = new Map();
      const requests = new Map();
      const refCounts = new Map();
      let rev = 0;
      let generation = 0;
      let requestId = 0;
      let totalBytes = 0;
      let disposed = false;
      const emit = () => {
        rev += 1;
        for (const fn of listeners) {
          try {
            fn();
          } catch {
            // isolate subscribers
          }
        }
      };
      const api = () => (ctx && ctx.remote && ctx.remote.workspaceFiles ? ctx.remote.workspaceFiles : null);

      function evict() {
        while (entries.size > 32 || totalBytes > 33554432) {
          const candidate = [...entries.entries()].find(([key, entry]) => !(refCounts.get(key) > 0) && !entry.refs);
          if (!candidate) return;
          const [key, entry] = candidate;
          entries.delete(key);
          totalBytes -= entry.bytes || 0;
          if (entry.objectUrl && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(entry.objectUrl);
        }
      }

      function ensure(sessionId, abs, version) {
        const key = sessionId + "|" + abs + "|" + version;
        const existing = entries.get(key);
        if (existing && (existing.status !== "error" || Date.now() < existing.retryAt)) {
          entries.delete(key);
          entries.set(key, existing);
          return existing;
        }
        const remote = api();
        if (!requests.has(key) && !disposed && remote && typeof remote.readBytes === "function") {
          const token = ++requestId;
          const requestGeneration = generation;
          requests.set(key, token);
          Promise.resolve()
            .then(() => remote.readBytes(sessionId, abs, {}))
            .then((res) => {
              if (disposed || generation !== requestGeneration || requests.get(key) !== token) return;
              if (res && res.ok && res.value && res.value.data) {
                if (res.value.version !== undefined && String(res.value.version) !== String(version)) throw new Error("workspace file version changed during read");
                const bytes = res.value.data instanceof Uint8Array ? res.value.data : new Uint8Array(res.value.data);
                const dims = readPngDimensions(bytes);
                if (!dims) throw new Error("invalid PNG dimensions");
                const low = String(abs).toLowerCase();
                const mime = low.endsWith(".webp") ? "image/webp" : low.endsWith(".gif") ? "image/gif" : "image/png";
                let url = null;
                if (typeof Blob !== "undefined" && typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
                  url = URL.createObjectURL(new Blob([bytes], { type: mime }));
                }
                const old = entries.get(key);
                if (old?.objectUrl && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(old.objectUrl);
                entries.delete(key);
                entries.set(key, {
                  status: "ready",
                  objectUrl: url,
                  bytes: bytes.byteLength,
                  refs: refCounts.get(key) || 0,
                  width: dims ? dims.width : null,
                  height: dims ? dims.height : null,
                });
              } else {
                entries.set(key, { status: "error", objectUrl: null, width: null, height: null, retryAt: Date.now() + 2000 });
              }
              totalBytes = [...entries.values()].reduce((sum, entry) => sum + (entry.bytes || 0), 0);
              evict();
              emit();
            })
            .catch(() => {
              if (disposed) return;
              if (generation === requestGeneration && requests.get(key) === token) entries.set(key, { status: "error", objectUrl: null, width: null, height: null, retryAt: Date.now() + 2000 });
              emit();
            })
            .finally(() => { if (requests.get(key) === token) requests.delete(key); });
        }
        const prefix = sessionId + "|" + abs + "|";
        let fallback = null;
        for (const [k, v] of entries) if (k.startsWith(prefix) && v && v.status === "ready") fallback = v;
        return fallback;
      }

      function reset() {
        generation += 1;
        requests.clear();
        if (typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
          for (const v of entries.values()) if (v && v.objectUrl) URL.revokeObjectURL(v.objectUrl);
        }
        entries.clear();
        totalBytes = 0;
        emit();
      }

      function retain(sessionId, abs, version) {
        const key = sessionId + "|" + abs + "|" + version;
        const count = (refCounts.get(key) || 0) + 1;
        refCounts.set(key, count);
        const entry = entries.get(key);
        if (entry) entry.refs = count;
        return () => {
          const next = Math.max(0, (refCounts.get(key) || 0) - 1);
          if (next === 0) refCounts.delete(key);
          else refCounts.set(key, next);
          const current = entries.get(key);
          if (current) current.refs = next;
          evict();
        };
      }

      return {
        getSnapshot: () => rev,
        subscribe(fn) {
          listeners.add(fn);
          return () => listeners.delete(fn);
        },
        ensure,
        retain,
        reset,
        dispose() {
          disposed = true;
          refCounts.clear();
          reset();
          listeners.clear();
        },
      };
    }

    // -----------------------------------------------------------------------
    // Preferences (localStorage; the host face is never involved)
    // -----------------------------------------------------------------------

    function createPrefsStore() {
      const listeners = new Set();
      const defaults = { enabled: true, showEvidence: false, tier: "strict" };
      const storage = () => {
        try {
          return typeof localStorage !== "undefined" ? localStorage : null;
        } catch {
          return null;
        }
      };
      const load = () => {
        let parsed = null;
        try {
          const st = storage();
          parsed = st ? safeJsonParse(st.getItem(PREFS_KEY) || "null") : null;
        } catch {
          parsed = null;
        }
        return {
          enabled: parsed && typeof parsed.enabled === "boolean" ? parsed.enabled : defaults.enabled,
          showEvidence: parsed && typeof parsed.showEvidence === "boolean" ? parsed.showEvidence : defaults.showEvidence,
          tier: parsed && parsed.tier === "loose" ? "loose" : "strict",
        };
      };
      let snap = load();
      const emit = () => {
        for (const fn of listeners) {
          try {
            fn();
          } catch {
            // isolate subscribers
          }
        }
      };
      return {
        getSnapshot: () => snap,
        subscribe(fn) {
          listeners.add(fn);
          return () => listeners.delete(fn);
        },
        set(patch) {
          const next = {
            enabled: typeof patch.enabled === "boolean" ? patch.enabled : snap.enabled,
            showEvidence: typeof patch.showEvidence === "boolean" ? patch.showEvidence : snap.showEvidence,
            tier: patch.tier === "loose" ? "loose" : patch.tier === "strict" ? "strict" : snap.tier,
          };
          if (next.enabled === snap.enabled && next.showEvidence === snap.showEvidence && next.tier === snap.tier) return;
          snap = next;
          try {
            const st = storage();
            if (st) st.setItem(PREFS_KEY, JSON.stringify(next));
          } catch {
            // storage unavailable: keep the in-memory preference
          }
          emit();
        },
        dispose() {
          listeners.clear();
        },
      };
    }

    // -----------------------------------------------------------------------
    // apply()
    // -----------------------------------------------------------------------

    exports.inject = [
      "slots",
      "remote",
      "remote.workspaceFiles",
      "sidebarRightTabs",
      "sidebarRight",
    ];

    exports.apply = function apply(ctx) {
      const cache = createImageCache(ctx);
      const prefsStore = createPrefsStore();
      const sidebarTabsSource = ctx.sidebarRight && ctx.sidebarRight.openTabs
        ? ctx.sidebarRight.openTabs
        : EMPTY_SOURCE;

      const safe = (label, fn) => {
        try {
          return fn();
        } catch (error) {
          try {
            if (typeof console !== "undefined" && console.warn) {
              console.warn("[" + PKG_ID + "] " + label + " skipped:", error);
            }
          } catch {
            // ignore
          }
          return undefined;
        }
      };

      safe("styles", () =>
        ctx.effect(
          () => {
            if (typeof document === "undefined" || !document.head) return () => {};
            let el = document.head.querySelector("style[" + STYLE_ATTR + "]");
            if (!el) {
              el = document.createElement("style");
              el.setAttribute(STYLE_ATTR, PKG_ID);
              el.textContent = CSS_TEXT;
              document.head.appendChild(el);
            }
            return () => {
              if (el && el.parentNode) el.parentNode.removeChild(el);
            };
          },
          "skill-pixel-art: styles",
        ),
      );

      safe("cache", () =>
        ctx.effect(
          () => () => {
            cache.dispose();
            prefsStore.dispose();
          },
          "skill-pixel-art: cache",
        ),
      );

      safe("connection-reset", () => {
        if (typeof ctx.on === "function") ctx.on("connection/reset", () => cache.reset());
      });

      /**
       * Resolve the displayed asset: the projection names the paths, the bytes
       * are fetched on demand, and only the 1× primary is ever requested.
       */
      function usePixelArt(props, selectedKey) {
        const prefs = useExternalSource(prefsStore);
        const view = useView(props, prefs.tier);
        useExternalSource(cache);

        const sessionId = props && props.sessionId ? props.sessionId : null;
        const assets = view && Array.isArray(view.assets) ? view.assets : [];
        const wantedKey = selectedKey || (view && view.activeKey) || null;
        const asset = wantedKey ? assets.find((a) => a.key === wantedKey) || assets.find((a) => a.key === view?.activeKey) || null : null;
        const primary = (asset && asset.primary) || (view && view.primary) || null;

        const hasRes = Boolean(props && typeof props.useResource === "function");
        // Unconditional hook call: an empty address yields {status:'none'}.
        const stat = hasRes ? props.useResource(prefs.enabled && sessionId && primary ? fileAddress(sessionId, primary) : "") : NONE;
        const absolutePath = stat && stat.status === "live" && stat.value ? stat.value.absolutePath : null;
        const fileVersion = String(stat && stat.status === "live" && stat.value ? stat.value.version || "0" : "0");
        React.useEffect(() => {
          if (!prefs.enabled || !absolutePath) return undefined;
          return cache.retain(sessionId, absolutePath, fileVersion);
        }, [prefs.enabled, sessionId, absolutePath, fileVersion]);

        let imageUrl = null;
        let dims = null;
        if (prefs.enabled && absolutePath) {
          const entry = cache.ensure(sessionId, absolutePath, fileVersion);
          if (entry) {
            imageUrl = entry.objectUrl;
            dims = entry.width && entry.height ? { w: entry.width, h: entry.height } : null;
          }
        }

        return {
          view: prefs.enabled ? view : null,
          sessionId,
          prefs,
          assets,
          asset,
          activeKey: asset ? asset.key : wantedKey,
          primary,
          imageUrl,
          dims,
        };
      }

      // --- Dock ------------------------------------------------------------

      function PixelDockPill(props) {
        const [expanded, setExpanded] = React.useState(false);
        const [dismissedTurn, setDismissedTurn] = React.useState(null);
        const [, setSidebarTick] = React.useState(0);
        const openedOnceRef = useRefSafe(false);
        const sidebarTabs = useExternalSource(sidebarTabsSource);
        const state = usePixelArt(props, null);
        const view = state.view;
        const interactive = Boolean(view && view.stage !== "idle" && view.stage !== "armed" && (view.primary || view.working));
        React.useEffect(() => {
          if (dismissedTurn !== null && (!view || view.turn !== dismissedTurn || view.stage === "idle")) {
            setDismissedTurn(null);
          }
        }, [dismissedTurn, view]);
        if (!interactive) return null;
        if (dismissedTurn !== null && dismissedTurn === view.turn) return null;

        const size = state.dims
          ? state.dims.w + "\u00d7" + state.dims.h
          : Array.isArray(view.size) && view.size[0]
            ? view.size[0] + "\u00d7" + view.size[1]
            : "";
        const meta = [stageLabel(view.stage), size, view.percent + "%"].filter(Boolean).join(" \u00b7 ");

        const sidebar = ctx.sidebarRight;
        const activeSidebarTab = sidebar && typeof sidebar.active === "function" ? sidebar.active() : null;
        const sidebarExpanded = sidebar && typeof sidebar.isExpanded === "function" ? sidebar.isExpanded() : false;
        const sidebarShowingPixelArt = Boolean(sidebarExpanded && activeSidebarTab && activeSidebarTab.kind === TAB_KIND);
        const toggleSidebar = () => {
          const active = sidebar && typeof sidebar.active === "function" ? sidebar.active() : null;
          const isExpanded = Boolean(sidebar && typeof sidebar.isExpanded === "function" && sidebar.isExpanded());
          if (isExpanded && active && active.kind === TAB_KIND) {
            if (typeof sidebar.hide === "function") sidebar.hide(active.id);
            else if (typeof sidebar.toggleExpanded === "function") sidebar.toggleExpanded();
            setSidebarTick((n) => n + 1);
            return;
          }
          if (state.sessionId && sidebar && typeof sidebar.openResource === "function") {
            sidebar.openResource(RESOURCE_PREFIX + state.sessionId);
            setSidebarTick((n) => n + 1);
          }
        };
        void sidebarTabs;

        return h(
          "div",
          null,
          h(
            "div",
            { className: "dpa-pill", role: "status" },
            state.imageUrl
              ? h("img", { className: "dpa-thumb", src: state.imageUrl, alt: view.title || "pixel art" })
              : h("span", { className: dotClass(view) }),
            h("span", { className: "dpa-title" }, view.title || "Pixel Art"),
            h("span", { className: "dpa-meta" }, meta),
            view.renders > 1 ? h("span", { className: "dpa-badge" }, "第 " + view.renders + " 轮") : null,
            h("span", { className: "dpa-spacer" }),
            view.working && view.percent < 100 && !["done", "aborted", "cancelled", "error"].includes(view.stage)
              ? h("div", { className: "dpa-bar" }, h("span", { style: { width: view.percent + "%" } }))
              : null,
            h("button", { type: "button", className: "dpa-btn", onClick: toggleSidebar }, sidebarShowingPixelArt ? "收起侧栏" : "侧栏看图"),
            h(
              "button",
              {
                type: "button",
                className: expanded ? "dpa-btn dpa-btn-active" : "dpa-btn",
                onClick: () => {
                  openedOnceRef.current = true;
                  setExpanded((v) => !v);
                },
              },
              expanded ? "收起" : "展开",
              h("span", { className: expanded ? "dpa-chev dpa-chev-open" : "dpa-chev" }, "\u25be"),
            ),
            h(
              "button",
              {
                type: "button",
                className: "dpa-btn dpa-btn-close",
                title: "暂时隐藏（该轮结束后自动清除）",
                onClick: () => {
                  setExpanded(false);
                  setDismissedTurn(view.turn);
                },
              },
              "\u00d7",
            ),
          ),
          h(
            "div",
            { className: expanded ? "dpa-drawer dpa-drawer-open" : "dpa-drawer", "aria-hidden": !expanded },
            h(
              "div",
              { className: "dpa-drawer-inner" },
              h(
                "div",
                { className: "dpa-drawer-scroll" },
                expanded || openedOnceRef.current ? h(PixelInspectorBody, { ...props, inline: true }) : null,
              ),
            ),
          ),
        );
      }

      // --- Inspector (sidebar pane + dock drawer) --------------------------

      function PixelInspectorBody(props) {
        const inline = Boolean(props && props.inline);
        const [zoomMode, setZoomMode] = React.useState("fit");
        const [bg, setBg] = React.useState("checker");
        const [showGrid, setShowGrid] = React.useState(false);
        const [showMini, setShowMini] = React.useState(true);
        const [showDetails, setShowDetails] = React.useState(false);
        const [pan, setPan] = React.useState({ x: 0, y: 0 });
        const [dragging, setDragging] = React.useState(false);
        const [natural, setNatural] = React.useState(null);
        const [analysis, setAnalysis] = React.useState(null);
        const [hoverPx, setHoverPx] = React.useState(null);
        const [highlightHex, setHighlightHex] = React.useState(null);
        const [copiedNote, setCopiedNote] = React.useState("");
        const [selectedKey, setSelectedKey] = React.useState(null);
        const [failedImageUrl, setFailedImageUrl] = React.useState(null);
        const [stageBox, setStageBox] = React.useState({ w: 320, h: 280 });
        const [pinMode, setPinMode] = React.useState(false);
        const [pinRegion, setPinRegion] = React.useState(null);
        const [pinPixel, setPinPixel] = React.useState(null);
        const stageRef = useRefSafe(null);
        const hlCanvasRef = useRefSafe(null);
        const dragRef = useRefSafe({ active: false, moved: false, startX: 0, startY: 0, origX: 0, origY: 0 });
        const pinDragRef = useRefSafe({ active: false, moved: false, x0: 0, y0: 0 });
        const zoomStateRef = useRefSafe({ eff: 1, baseW: 0, baseH: 0, panX: 0, panY: 0 });
        const imgRef = useRefSafe(null);
        const copyTimerRef = useRefSafe(null);
        const detailsRef = useRefSafe(null);

        const syncFromImageEl = (el, url) => {
          if (!el || !(el.naturalWidth > 0 && el.naturalHeight > 0)) return;
          setNatural((prev) =>
            prev && prev.url === url && prev.w === el.naturalWidth && prev.h === el.naturalHeight
              ? prev
              : { url, w: el.naturalWidth, h: el.naturalHeight },
          );
          const decoded = analyzeImageElement(el);
          if (decoded) setAnalysis({ url, data: decoded });
        };

        const state = usePixelArt(props, selectedKey);
        const view = state.view;
        const hasAsset = Boolean(view && (state.primary || state.assets.length > 0));

        const selectedWidth = state.asset && Number.isInteger(state.asset.width) ? state.asset.width : state.activeKey === view?.activeKey ? view?.size?.[0] : null;
        const selectedHeight = state.asset && Number.isInteger(state.asset.height) ? state.asset.height : state.activeKey === view?.activeKey ? view?.size?.[1] : null;
        const baseW = (natural && natural.url === state.imageUrl ? natural.w : null) || state.dims?.w || selectedWidth || null;
        const baseH = (natural && natural.url === state.imageUrl ? natural.h : null) || state.dims?.h || selectedHeight || null;
        const eff = zoomMode === "fit" ? computeFitZoom(baseW, baseH, stageBox.w, stageBox.h) : Math.min(maxZoomFor(baseW, baseH), zoomMode);

        zoomStateRef.current = { eff, baseW: baseW || 0, baseH: baseH || 0, panX: pan.x, panY: pan.y };

        React.useEffect(() => {
          setHoverPx(null);
          setHighlightHex(null);
          setPinRegion(null);
          setPinPixel(null);
          setFailedImageUrl(null);
          if (state.imageUrl && imgRef.current && imgRef.current.complete && imgRef.current.naturalWidth > 0) {
            syncFromImageEl(imgRef.current, state.imageUrl);
          }
        }, [state.imageUrl]);

        React.useEffect(() => () => {
          if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
        }, []);

        React.useEffect(() => {
          if (!showDetails) return () => {};
          const el = detailsRef.current;
          if (!el) return () => {};
          const reveal = () => {
            const drawer = typeof el.closest === "function" ? el.closest(".dpa-drawer-scroll") : null;
            if (drawer && typeof drawer.scrollTo === "function") {
              drawer.scrollTo({ top: drawer.scrollHeight, behavior: "smooth" });
            } else if (typeof el.scrollIntoView === "function") {
              el.scrollIntoView({ behavior: "smooth", block: "nearest" });
            }
          };
          let rafId = 0;
          let t1 = 0;
          let t2 = 0;
          if (typeof requestAnimationFrame === "function") rafId = requestAnimationFrame(reveal);
          else reveal();
          if (typeof setTimeout === "function") {
            t1 = setTimeout(reveal, 80);
            t2 = setTimeout(reveal, 260);
          }
          return () => {
            if (rafId && typeof cancelAnimationFrame === "function") cancelAnimationFrame(rafId);
            if (t1 && typeof clearTimeout === "function") clearTimeout(t1);
            if (t2 && typeof clearTimeout === "function") clearTimeout(t2);
          };
        }, [showDetails]);

        React.useEffect(() => {
          const el = stageRef.current;
          if (!el || typeof ResizeObserver !== "function") return () => {};
          const updateSize = () => {
            const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
            if (rect && rect.width > 0 && rect.height > 0) {
              setStageBox((prev) =>
                Math.abs(prev.w - rect.width) < 2 && Math.abs(prev.h - rect.height) < 2
                  ? prev
                  : { w: Math.round(rect.width), h: Math.round(rect.height) },
              );
            }
          };
          updateSize();
          const ro = new ResizeObserver(updateSize);
          ro.observe(el);
          return () => ro.disconnect();
        }, [hasAsset, inline]);

        React.useEffect(() => {
          const el = stageRef.current;
          if (!el || typeof el.addEventListener !== "function") return () => {};
          const onWheel = (e) => {
            const cur = zoomStateRef.current;
            if (!imgRef.current || !imgRef.current.complete || !imgRef.current.naturalWidth || !cur.baseW || !cur.baseH) return;
            const dir = e.deltaY < 0 ? 1 : e.deltaY > 0 ? -1 : 0;
            if (dir === 0) return;
            const nextZ = stepZoom(cur.eff, dir, Boolean(e.ctrlKey || e.metaKey), cur.baseW, cur.baseH);
            if (nextZ === cur.eff) return;
            e.preventDefault();
            e.stopPropagation();
            const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
            if (rect) {
              const cx = rect.left + rect.width / 2;
              const cy = rect.top + rect.height / 2;
              const dx = e.clientX - cx - cur.panX;
              const dy = e.clientY - cy - cur.panY;
              const ratio = nextZ / cur.eff;
              setPan({
                x: Math.round(e.clientX - cx - dx * ratio),
                y: Math.round(e.clientY - cy - dy * ratio),
              });
            }
            setZoomMode(nextZ);
          };
          el.addEventListener("wheel", onWheel, { passive: false });
          return () => el.removeEventListener("wheel", onWheel);
        }, [hasAsset, inline]);

        React.useEffect(() => {
          const canvas = hlCanvasRef.current;
          if (!canvas || typeof canvas.getContext !== "function") return;
          const a = analysis && analysis.url === state.imageUrl ? analysis.data : null;
          if (!a || !highlightHex) {
            const c2 = canvas.getContext("2d");
            if (c2) c2.clearRect(0, 0, canvas.width || 1, canvas.height || 1);
            return;
          }
          canvas.width = a.w;
          canvas.height = a.h;
          const c2 = canvas.getContext("2d");
          if (!c2) return;
          const out = c2.createImageData(a.w, a.h);
          const src = a.pixels;
          const dst = out.data;
          for (let i = 0; i < src.length; i += 4) {
            if (src[i + 3] === 0) continue;
            const hex = rgbToHex(src[i], src[i + 1], src[i + 2]);
            if (hex !== highlightHex) {
              dst[i] = 10;
              dst[i + 1] = 12;
              dst[i + 2] = 16;
              dst[i + 3] = 175;
            }
          }
          c2.putImageData(out, 0, 0);
        }, [highlightHex, analysis, state.imageUrl]);

        const paneClass = inline ? "dpa-pane dpa-pane-inline" : "dpa-pane dpa-pane-full";

        if (!hasAsset) {
          return h(
            "div",
            { className: paneClass },
            h(
              "div",
              { className: "dpa-empty" },
              view && view.armedBy
                ? view.working && (view.stage === "spec" || view.stage === "rendering")
                  ? (view.stage === "spec" ? "正在" + stageLabel(view.stage) : stageLabel(view.stage)) + "（" + view.percent + "%），一旦渲染出 1× 原图 PNG，这里会自动加载像素预览。"
                  : "本会话已触发 deterministic-pixel-art（" +
                    (ARMED_BY_LABEL[view.armedBy] || view.armedBy) +
                    "），但还没有产生可预览的原图 PNG。触发后一旦渲染出 1× 原图，这里会自动出现预览。"
                : "当前会话没有像素画任务。使用 " +
                    SKILL_NAME +
                    " Skill（或输入 /" +
                    SKILL_NAME +
                    "）画图时，这里会自动显示 1× 原图预览与质量指标。普通对话、讲解像素画原理、以及生图模型出的图都不会触发这里。",
            ),
            view ? h(EvidenceBlock, { view }) : null,
          );
        }

        const sizeText = baseW && baseH ? baseW + "\u00d7" + baseH : "";
        const rw = baseW ? baseW * eff : 0;
        const rh = baseH ? baseH * eff : 0;
        const imgStyle = baseW && baseH
          ? { width: rw + "px", height: rh + "px" }
          : { maxWidth: "100%", maxHeight: "220px", height: "auto" };
        const title = (state.asset && state.asset.title) || view.title || "Pixel Art";
        const activeAnalysis = analysis && analysis.url === state.imageUrl ? analysis.data : null;

        const notifyCopied = (label) => {
          Promise.resolve(copyToClipboard(label)).then(() => {
            setCopiedNote("已复制 " + label);
            if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
            if (typeof setTimeout === "function") copyTimerRef.current = setTimeout(() => setCopiedNote(""), 2200);
          }).catch(() => {});
        };

        const stepZoomCentered = (dir) => {
          const nextZ = stepZoom(eff, dir, false, baseW, baseH);
          if (nextZ === eff) return;
          const ratio = nextZ / eff;
          setPan((p) => ({ x: Math.round(p.x * ratio), y: Math.round(p.y * ratio) }));
          setZoomMode(nextZ);
        };
        const zoomIn = () => stepZoomCentered(1);
        const zoomOut = () => stepZoomCentered(-1);
        const resetView = () => {
          setZoomMode("fit");
          setPan({ x: 0, y: 0 });
        };

        const samplePixelAt = (clientX, clientY) => {
          if (!baseW || !baseH) return null;
          let px = -1;
          let py = -1;
          if (imgRef.current && typeof imgRef.current.getBoundingClientRect === "function") {
            const rect = imgRef.current.getBoundingClientRect();
            if (!rect || rect.width <= 0 || rect.height <= 0) return null;
            px = Math.floor(((clientX - rect.left) / rect.width) * baseW);
            py = Math.floor(((clientY - rect.top) / rect.height) * baseH);
          } else if (stageRef.current && typeof stageRef.current.getBoundingClientRect === "function") {
            const rect = stageRef.current.getBoundingClientRect();
            const left = rect.left + rect.width / 2 + pan.x - rw / 2;
            const top = rect.top + rect.height / 2 + pan.y - rh / 2;
            px = Math.floor((clientX - left) / eff);
            py = Math.floor((clientY - top) / eff);
          } else {
            return null;
          }
          if (px < 0 || px >= baseW || py < 0 || py >= baseH) return null;
          let hex = "";
          let a = null;
          if (activeAnalysis && activeAnalysis.w === baseW && activeAnalysis.h === baseH) {
            const idx = (py * baseW + px) * 4;
            a = activeAnalysis.pixels[idx + 3];
            hex = a > 0 ? rgbToHex(activeAnalysis.pixels[idx], activeAnalysis.pixels[idx + 1], activeAnalysis.pixels[idx + 2]) : "透明";
          }
          return { x: px, y: py, hex, a };
        };

        const updateHoverPixel = (e) => {
          setHoverPx(samplePixelAt(e.clientX, e.clientY));
        };

        const onStageMouseDown = (e) => {
          if (e.button !== 0) return;
          if (pinMode || e.shiftKey) {
            const hit = samplePixelAt(e.clientX, e.clientY);
            if (!hit) return;
            pinDragRef.current = { active: true, moved: false, x0: hit.x, y0: hit.y };
            setPinRegion({ x: hit.x, y: hit.y, w: 1, h: 1 });
            setPinPixel(null);
            return;
          }
          dragRef.current = { active: true, moved: false, startX: e.clientX, startY: e.clientY, origX: pan.x, origY: pan.y };
          setDragging(true);
        };
        const onStageMouseMove = (e) => {
          if (pinDragRef.current.active) {
            const hit = samplePixelAt(e.clientX, e.clientY);
            if (hit) {
              if (hit.x !== pinDragRef.current.x0 || hit.y !== pinDragRef.current.y0) {
                pinDragRef.current.moved = true;
              }
              const x = Math.min(pinDragRef.current.x0, hit.x);
              const y = Math.min(pinDragRef.current.y0, hit.y);
              const w = Math.abs(hit.x - pinDragRef.current.x0) + 1;
              const h = Math.abs(hit.y - pinDragRef.current.y0) + 1;
              setPinRegion({ x, y, w, h });
            }
            updateHoverPixel(e);
            return;
          }
          if (dragRef.current.active) {
            const dx = e.clientX - dragRef.current.startX;
            const dy = e.clientY - dragRef.current.startY;
            if (Math.abs(dx) > 3 || Math.abs(dy) > 3) dragRef.current.moved = true;
            setPan({ x: dragRef.current.origX + dx, y: dragRef.current.origY + dy });
            return;
          }
          updateHoverPixel(e);
        };
        const onStageMouseUp = (e) => {
          if (pinDragRef.current.active && e.button === 0) {
            const wasMoved = pinDragRef.current.moved;
            pinDragRef.current.active = false;
            pinDragRef.current.moved = false;
            if (!wasMoved) {
              const hit = samplePixelAt(e.clientX, e.clientY);
              if (hit) {
                setPinRegion(null);
                setPinPixel({ x: hit.x, y: hit.y, hex: hit.hex });
                if (hit.hex && hit.hex !== "透明") setHighlightHex(hit.hex);
              }
            }
            return;
          }
          if (!dragRef.current.active || e.button !== 0) return;
          const wasMoved = dragRef.current.moved;
          dragRef.current.active = false;
          dragRef.current.moved = false;
          setDragging(false);
          if (!wasMoved) {
            const hit = samplePixelAt(e.clientX, e.clientY);
            if (hit) {
              setPinPixel({ x: hit.x, y: hit.y, hex: hit.hex });
              if (hit.hex && hit.hex !== "透明") notifyCopied(hit.hex);
            }
          }
        };
        const onStageMouseLeave = () => {
          pinDragRef.current.active = false;
          dragRef.current.active = false;
          setDragging(false);
          setHoverPx(null);
        };

        const gridLineColor =
          bg === "dark" ? "rgba(255,255,255,0.20)" : bg === "light" ? "rgba(0,0,0,0.18)" : "rgba(120,126,138,0.32)";
        const gridStyle = showGrid && eff >= 6 && baseW && baseH
          ? {
              backgroundImage:
                "linear-gradient(to right," + gridLineColor + " 1px,transparent 1px),linear-gradient(to bottom," + gridLineColor + " 1px,transparent 1px)",
              backgroundSize: eff + "px " + eff + "px",
            }
          : null;

        const stageClass = [
          "dpa-stage",
          inline ? "dpa-stage-inline" : "dpa-stage-full",
          "dpa-stage-" + bg,
          pinMode ? "dpa-stage-pin" : dragging ? "dpa-stage-grabbing" : "dpa-stage-grab",
        ].join(" ");

        const miniScale = baseW && baseH ? Math.min(1, 64 / Math.max(baseW, baseH)) : 1;
        const miniW = baseW ? Math.max(1, Math.round(baseW * miniScale)) : 16;
        const miniH = baseH ? Math.max(1, Math.round(baseH * miniScale)) : 16;

        return h(
          "div",
          { className: paneClass },
          state.assets.length > 1
            ? h(
                "div",
                { className: "dpa-toolbar" },
                h("span", { className: "dpa-meta" }, "资产:"),
                ...state.assets.map((asset) =>
                  h(
                    "button",
                    {
                      key: "asset-" + asset.key,
                      type: "button",
                      className: asset.key === state.activeKey ? "dpa-btn dpa-btn-active" : "dpa-btn",
                      onClick: () => {
                        setSelectedKey(asset.key);
                        setHighlightHex(null);
                      },
                    },
                    asset.title,
                  ),
                ),
              )
            : null,
          h(
            "div",
            { className: "dpa-toolbar" },
            h("strong", null, title),
            h("span", { className: "dpa-meta" }, stageLabel(view.stage) + " \u00b7 " + view.percent + "%"),
            h("span", { className: "dpa-spacer" }),
            h("button", { type: "button", className: "dpa-btn", title: "缩小", onClick: zoomOut }, "−"),
            h("span", { className: "dpa-meta" }, zoomMode === "fit" ? "自动(" + eff + "\u00d7)" : eff + "\u00d7"),
            h("button", { type: "button", className: "dpa-btn", title: "放大", onClick: zoomIn }, "+"),
            h("button", { type: "button", className: zoomMode === "fit" ? "dpa-btn dpa-btn-active" : "dpa-btn", onClick: resetView }, "适应"),
          ),
          h(
            "div",
            { className: "dpa-toolbar" },
            h("span", { className: "dpa-meta" }, "背景:"),
            ...[
              ["checker", "棋盘"],
              ["dark", "深"],
              ["light", "浅"],
            ].map(([id, label]) =>
              h(
                "button",
                {
                  key: "bg-" + id,
                  type: "button",
                  className: bg === id ? "dpa-btn dpa-btn-active" : "dpa-btn",
                  onClick: () => setBg(id),
                },
                label,
              ),
            ),
            h(
              "button",
              { type: "button", className: showGrid ? "dpa-btn dpa-btn-active" : "dpa-btn", title: "放大 ≥6× 时显示像素网格", onClick: () => setShowGrid((v) => !v) },
              "网格",
            ),
            h(
              "button",
              { type: "button", className: pinMode ? "dpa-btn dpa-btn-active" : "dpa-btn", title: "框选 [DPA_PIN] 区域（或按住 Shift 拖拽）", onClick: () => setPinMode((v) => !v) },
              "框选Pin",
            ),
            !inline
              ? h(
                  "button",
                  { type: "button", className: showMini ? "dpa-btn dpa-btn-active" : "dpa-btn", onClick: () => setShowMini((v) => !v) },
                  "1×小窗",
                )
              : null,
            h("span", { className: "dpa-meta", style: { marginLeft: "auto" } }, (sizeText ? sizeText + " \u00b7 " : "") + "1× 原图"),
          ),
          h(
            "div",
            {
              ref: stageRef,
              className: stageClass,
              title: "滚轮缩放 · Ctrl+滚轮切倍率 · 拖拽平移 · 双击回正",
              onMouseDown: onStageMouseDown,
              onMouseMove: onStageMouseMove,
              onMouseUp: onStageMouseUp,
              onMouseLeave: onStageMouseLeave,
              onDoubleClick: resetView,
            },
            state.imageUrl && failedImageUrl !== state.imageUrl
              ? h(
                  "div",
                  { className: "dpa-canvas-wrap", style: { transform: "translate(" + pan.x + "px," + pan.y + "px)" } },
                  h("img", {
                    ref: imgRef,
                    className: "dpa-pixel-img",
                    src: state.imageUrl,
                    alt: title,
                    draggable: false,
                    style: imgStyle,
                    onLoad: (e) => syncFromImageEl(e && e.currentTarget, state.imageUrl),
                    onError: () => { setNatural(null); setFailedImageUrl(state.imageUrl); },
                  }),
                  highlightHex && baseW && baseH
                    ? h("canvas", { ref: hlCanvasRef, className: "dpa-hl-canvas", style: { width: rw + "px", height: rh + "px" } })
                    : null,
                  gridStyle ? h("div", { className: "dpa-grid-overlay", style: gridStyle }) : null,
                  pinRegion && baseW && baseH
                    ? h("div", {
                        className: "dpa-pin-box",
                        style: {
                          left: pinRegion.x * eff + "px",
                          top: pinRegion.y * eff + "px",
                          width: pinRegion.w * eff + "px",
                          height: pinRegion.h * eff + "px",
                        },
                      })
                    : null,
                  hoverPx && baseW && baseH
                    ? h("div", {
                        className: "dpa-reticle",
                        style: { left: hoverPx.x * eff + "px", top: hoverPx.y * eff + "px", width: eff + "px", height: eff + "px" },
                      })
                    : null,
                )
              : h("span", { className: "dpa-meta" }, "等待 1× 原图 PNG 写入…"),
            !inline && showMini && state.imageUrl && failedImageUrl !== state.imageUrl && baseW && baseH
              ? h(
                  "div",
                  { className: "dpa-mini" },
                  h(
                    "div",
                    { className: "dpa-mini-box" },
                    h("img", {
                      className: "dpa-pixel-img",
                      src: state.imageUrl,
                      alt: "1x",
                      style: { width: miniW + "px", height: miniH + "px" },
                    }),
                  ),
                  h("span", { className: "dpa-mini-label" }, miniScale === 1 ? "1× 实寸" : "缩略"),
                )
              : null,
          ),
          h(
            "div",
            { className: "dpa-footer" },
            h(
              "div",
              { className: "dpa-hud" },
              h(
                "span",
                null,
                hoverPx
                  ? "(" + hoverPx.x + ", " + hoverPx.y + ") " + (hoverPx.hex || "") + (hoverPx.a !== null ? " α=" + hoverPx.a : "")
                  : copiedNote || "滚轮缩放 · Ctrl+滚轮切倍率 · 拖拽平移",
              ),
              h(
                "span",
                null,
                "画布 " +
                  (sizeText || "—") +
                  (activeAnalysis
                    ? " · " + activeAnalysis.colorCount + " 色 · 非透明覆盖 " + activeAnalysis.opaquePct + "% · 孤立点 " + activeAnalysis.isolated4
                    : ""),
              ),
            ),
            activeAnalysis && activeAnalysis.palette.length > 0
              ? h(
                  "div",
                  { className: "dpa-palette" },
                  ...activeAnalysis.palette.map((c) =>
                    h("button", {
                      key: "sw-" + c.hex,
                      type: "button",
                      className: highlightHex === c.hex ? "dpa-swatch dpa-swatch-active" : "dpa-swatch",
                      title: c.hex + " (" + c.count + " px · " + c.pct + "%)，点击高亮/复制",
                      style: { backgroundColor: c.hex },
                      onClick: () => {
                        setHighlightHex((prev) => (prev === c.hex ? null : c.hex));
                        notifyCopied(c.hex);
                      },
                    }),
                  ),
                  highlightHex
                    ? h("button", { type: "button", className: "dpa-btn", onClick: () => setHighlightHex(null) }, "清除高亮")
                    : null,
                )
              : null,
            pinRegion || pinPixel || highlightHex
              ? h(
                  "div",
                  { className: "dpa-pin-bar" },
                  h(
                    "span",
                    { className: "dpa-meta" },
                    pinRegion
                      ? "[DPA_PIN] 区域 (" + pinRegion.x + "," + pinRegion.y + "," + pinRegion.w + "×" + pinRegion.h + ")"
                      : pinPixel
                        ? "[DPA_PIN] 像素 (" + pinPixel.x + "," + pinPixel.y + ") " + (pinPixel.hex || "")
                        : "[DPA_PIN] 色块 " + highlightHex,
                  ),
                  h("span", { className: "dpa-spacer" }),
                  h(
                    "button",
                    {
                      type: "button",
                      className: "dpa-btn dpa-btn-active",
                      onClick: () => {
                        const cmd = formatDpaPinPrompt({
                          primary: state.primary || title,
                          region: pinRegion,
                          pixel: pinPixel,
                          color: (pinPixel && pinPixel.hex) || highlightHex,
                        });
                        notifyCopied(cmd);
                      },
                    },
                    "复制 [DPA_PIN] 指令",
                  ),
                  h(
                    "button",
                    {
                      type: "button",
                      className: "dpa-btn",
                      onClick: () => {
                        setPinRegion(null);
                        setPinPixel(null);
                      },
                    },
                    "清除",
                  ),
                )
              : null,
            h(
              "div",
              { className: "dpa-details-bar" },
              h("span", null, "触发来源: " + (ARMED_BY_LABEL[view.armedBy] || view.armedBy || "—") + " · 轮次 " + (view.renders || 0)),
              h("span", { className: "dpa-spacer" }),
              h(
                "button",
                {
                  type: "button",
                  className: showDetails ? "dpa-btn dpa-btn-active" : "dpa-btn",
                  "aria-expanded": showDetails,
                  onClick: () => setShowDetails((v) => !v),
                },
                "详情",
                h("span", { className: showDetails ? "dpa-chev dpa-chev-open" : "dpa-chev" }, "\u25be"),
              ),
            ),
            h(
              "div",
              {
                ref: detailsRef,
                className: showDetails ? "dpa-collapse dpa-collapse-open" : "dpa-collapse",
                "aria-hidden": !showDetails,
              },
              h(
                "div",
                { className: "dpa-collapse-inner" },
                h(
                  "div",
                  { className: "dpa-details-box" },
                  view.note ? h("div", { className: "dpa-meta" }, view.note) : null,
                  h(
                    "div",
                    {
                      className: "dpa-meta dpa-copyable",
                      title: "点击复制路径: " + (state.primary || ""),
                      onClick: () => state.primary && notifyCopied(state.primary),
                    },
                    "原图路径: " + (state.primary || "—"),
                  ),
                  h(
                    "div",
                    { className: "dpa-details-hint" },
                    "操作提示：滚轮缩放 · Ctrl+滚轮切倍率 · 拖拽平移 · 双击回正 · 单击像素复制色值",
                  ),
                  h(EvidenceBlock, { view }),
                ),
              ),
            ),
          ),
        );
      }

      /** Why this UI is on screen: the host fold's own audit trail. */
      function EvidenceBlock({ view }) {
        const prefs = useExternalSource(prefsStore);
        if (!prefs.showEvidence) return null;
        const rows = Array.isArray(view.evidence) ? view.evidence : [];
        return h(
          "div",
          { className: "dpa-evidence" },
          h("div", null, "触发审计（host projection，最近 " + rows.length + " 条）:"),
          rows.length === 0
            ? h("div", null, "—")
            : rows.map((row, i) =>
                h("div", { key: "ev-" + i },
                  h("code", null, "#" + row.seq + " " + row.kind),
                  row.detail ? " " + row.detail : "",
                ),
              ),
          Array.isArray(view.candidates) && view.candidates.length > 0
            ? h("div", null, "未采纳的 PNG 候选: " + view.candidates.map(basenameOf).join(", "))
            : null,
        );
      }

      // --- Settings + plugin page -----------------------------------------

      function SettingsControls() {
        const prefs = useExternalSource(prefsStore);
        return h(
          "div",
          { className: "dpa-set-row" },
          h("div", { className: "dpa-set-title" }, "像素画实时预览"),
          h(
            "div",
            { className: "dpa-set-desc" },
            "使用 " +
              SKILL_NAME +
              " 创作像素画时，在输入框上方显示进度，并在右侧栏提供 1\u00d7 无损预览、滚轮缩放、像素网格与取色色板。",
          ),
          h(
            "div",
            { className: "dpa-set-line" },
            h("span", { className: "dpa-meta" }, "启用:"),
            h(
              "button",
              {
                type: "button",
                className: prefs.enabled ? "dpa-btn dpa-btn-active" : "dpa-btn",
                onClick: () => prefsStore.set({ enabled: true }),
              },
              "开启",
            ),
            h(
              "button",
              {
                type: "button",
                className: !prefs.enabled ? "dpa-btn dpa-btn-active" : "dpa-btn",
                onClick: () => prefsStore.set({ enabled: false }),
              },
              "关闭",
            ),
          ),
          h(
            "div",
            { className: "dpa-set-line" },
            h("span", { className: "dpa-meta" }, "触发档位:"),
            h(
              "button",
              {
                type: "button",
                className: prefs.tier === "strict" ? "dpa-btn dpa-btn-active" : "dpa-btn",
                onClick: () => prefsStore.set({ tier: "strict" }),
              },
              "严格（仅 Skill）",
            ),
            h(
              "button",
              {
                type: "button",
                className: prefs.tier === "loose" ? "dpa-btn dpa-btn-active" : "dpa-btn",
                onClick: () => prefsStore.set({ tier: "loose" }),
              },
              "宽松（含手写小画布脚本）",
            ),
          ),
          h(
            "div",
            { className: "dpa-set-line" },
            h("span", { className: "dpa-meta" }, "触发审计:"),
            h(
              "button",
              {
                type: "button",
                className: prefs.showEvidence ? "dpa-btn dpa-btn-active" : "dpa-btn",
                onClick: () => prefsStore.set({ showEvidence: !prefs.showEvidence }),
              },
              prefs.showEvidence ? "显示" : "隐藏",
            ),
          ),
          h(
            "div",
            { className: "dpa-set-desc" },
            prefs.tier === "strict"
              ? "严格档（推荐）：仅在调用 /" + SKILL_NAME + " 或使用本 Skill 工具链画图时显示预览；日常聊天与通用生图不会误触发。"
              : "宽松档：除本 Skill 外，也会识别你让 AI 手写的 ≤256px 像素画脚本并显示预览。",
          ),
        );
      }

      function BundleConfig(props) {
        const prefs = useExternalSource(prefsStore);
        if (props && props.view === "summary") {
          return h("span", null, "像素画预览：" + (prefs.enabled ? "开启" : "关闭"));
        }
        return h(SettingsControls, null);
      }

      // --- Registrations ---------------------------------------------------

      safe("sidebar-tab-type", () =>
        ctx.effect(
          () =>
            ctx.sidebarRightTabs.register({
              id: TAB_ID,
              kind: TAB_KIND,
              patterns: ["dsh-resource://pixel-art/**"],
              priority: "extension",
              canOpen: (address) => typeof address === "string" && address.startsWith(RESOURCE_PREFIX),
              title: () => "Pixel Preview",
            }),
          "skill-pixel-art: sidebar tab type",
        ),
      );

      safe("dock", () =>
        ctx.slots.inject("conversation.input.dock", () =>
          ctx.slots.register(
            { name: "conversation.input.dock", id: DOCK_SLOT_ID, order: 45, label: "Pixel Art" },
            PixelDockPill,
          ),
        ),
      );

      safe("tab-title", () =>
        ctx.slots.inject("sidebar.right.pane.tab.title", () =>
          ctx.slots.register({ name: "sidebar.right.pane.tab.title", key: TAB_ID }, function PixelTabTitle(props) {
            const prefs = useExternalSource(prefsStore);
            const view = useView(props, prefs.tier);
            return h("span", null, prefs.enabled && view && view.title ? "Pixel \u00b7 " + view.title : "Pixel Preview");
          }),
        ),
      );

      safe("tab-body", () =>
        ctx.slots.inject("sidebar.right.pane.tab", () =>
          ctx.slots.register({ name: "sidebar.right.pane.tab", key: TAB_ID }, PixelInspectorBody),
        ),
      );

      safe("settings-row", () =>
        ctx.slots.inject("settings.general.group.display.item", () =>
          ctx.slots.register(
            { name: "settings.general.group.display.item", id: SETTINGS_ROW_ID, order: 90, label: "Pixel Art Preview" },
            function SettingsRow() {
              return h(SettingsControls, null);
            },
          ),
        ),
      );

      safe("bundle-config", () =>
        ctx.slots.inject("plugins.bundle.config", () =>
          ctx.slots.register({ name: "plugins.bundle.config", key: PKG_ID }, BundleConfig),
        ),
      );

      // One startup line so a real-machine check can confirm the browser half
      // mounted (DSH forwards renderer console output to its log).
      safe("ready-log", () => {
        if (typeof console !== "undefined" && typeof console.info === "function") {
          console.info("[" + PKG_ID + "] ui ready · projection=" + PROJECTION_KEY + " · slots=dock/pane/tab-title/settings/bundle-config");
        }
      });
    };

    return module.exports;
  },
});
