/**
 * The `pixelArt` session-projection unit — the single, host-side trigger and
 * progress fold for the deterministic-pixel-art companion UI.
 *
 * Why a projection instead of client-side event sniffing:
 *  - `@deepseek-ai/dsh-session-projection` drives every registered unit over
 *    every committed Session event on the Host, keeps the value current by
 *    construction, validates it once, and ships the whole value to clients
 *    through the Session Controller (`projection` frames + the history-tail
 *    baseline). A client therefore needs **zero** event subscriptions and
 *    zero fold logic: it calls `props.useProjection('pixelArt')`.
 *  - The fold is a pure function of the persisted event log, so reopening a
 *    Session (or restarting DSH) reproduces exactly the same UI state. That is
 *    what makes cross-turn revision "just work".
 *  - Nothing is written to the workspace: no progress JSON, no marker files.
 *    The optional projection cache lives in DSH's own profile storage.
 *
 * Trigger discipline (the reason this file is stricter than the v0.2 client):
 *  INTENT (arms) — any one of:
 *    - `tool/call` name `skill` with `{"name":"deterministic-pixel-art"}`
 *    - `user/message` with `source.kind === 'skill-invocation'` and the Skill
 *      name (the injection the Host logs for `/deterministic-pixel-art`)
 *    - a shell/PTC call whose command carries the Skill toolkit fingerprint
 *      (`pixel_art.py`, `asset_toolkit.py`, `deterministic-pixel-art/scripts`,
 *      `pixelart/`) — this can only appear if the Skill was actually executed
 *    - an explicit `[DPA_UI] {...}` stdout line
 *  EVIDENCE (shows a primary PNG) — any one of:
 *    - `[DPA_UI] {"stage":"render","primary":...}` marker
 *    - `--out <file.png>` of a Skill toolkit command
 *    - `deliverables/presented` files inside an armed Session
 *  NEGATIVE (never a primary):
 *    - `read_image` / `Image.open()` inspection of any PNG (fixes the v0.2 bug
 *      where a 10× `*-preview.png` / `center-zoom.png` became the "primary")
 *    - preview/zoom/upscale/contact-sheet names, and DSH attachment paths
 *  Never an arming source: user prose. "画一张像素风壁纸" or "解释像素画原理"
 *  cannot arm the unit, so an image-generation tool can never light this UI up.
 *
 * @module dsh-skill-deterministic-pixel-art/projection
 */

/** Projection key registered on `ctx.sessionProjections`. */
export const PROJECTION_KEY = 'pixelArt'
/** Optional second key for the loose tier (see {@link pixelArtLooseProjection}). */
export const LOOSE_PROJECTION_KEY = 'pixelArtLoose'
/** Bump when the state shape or fold semantics change (invalidates cached checkpoints). */
export const STATE_VERSION = 5
/** The Skill this UI belongs to. */
export const SKILL_NAME = 'deterministic-pixel-art'
const ERROR_RETRY_NOTE = '上一步执行返回错误，等待自动修正'
const VALID_STAGES = ['idle', 'armed', 'spec', 'rendering', 'revising', 'inspecting', 'delivering', 'rebuilding', 'delivered', 'done', 'aborted', 'cancelled', 'error']
const VIEW_CACHE = new WeakMap()

/** Command fingerprints proving the Skill toolkit actually ran. */
const SKILL_CLI_RE = /(?:pixel_art\.py|asset_toolkit\.py|deterministic-pixel-art[\\/]scripts|pixelart[\\/])/iu
/** `[DPA_UI] {"stage":...}` stdout marker. */
const MARKER_RE = /^[ \t]*\[DPA_UI\][ \t]*(\{[^\n]*\})[ \t]*$/gmu
/** Tool result text that saves/renders a PNG. */
const RENDER_CMD_RE = /\.(?:save|write)\s*\(|--out\b|\brender\b/iu
/** Auxiliary-image name shapes that must never become the 1× primary. */
const AUX_NAME_RE =
  /(?:^|[-_.@])(?:preview|upscaled?|scaled?|zoom|crop|enlarged?|grid|thumb(?:nail)?|contact|sheet|atlas-?review|\d{1,2}x)(?=[-_.]|\.|$)/iu
/** Descriptions that mark a presented file as a preview. */
const AUX_DESC_RE = /(?:放大|预览|缩放|缩小|upscal|preview|zoom|scal)/iu
/** Upper bound on remembered call ids (state must stay small plain JSON). */
const CALL_MEMORY = 32
/** Upper bound on retained evidence entries. */
const EVIDENCE_MEMORY = 6

/**
 * Optional "loose" tier, disabled by default. It recognises a model that
 * hand-writes a procedural pixel script instead of using the Skill toolkit,
 * and it is still evidence-based rather than keyword-based: the call must
 * write a PNG, use an explicit pixel-construction primitive, declare a canvas
 * of at most 256 px, and come from a tool that is not an image generator.
 */
const PIXEL_PRIMITIVE_RE =
  /(?:Image\.new\s*\(|putpixel\s*\(|write_rgba_png|render_spec|pixel_grid|from\s+pixelart\b|Canvas\s*\()/iu
const IMAGE_GEN_TOOL_RE =
  /(?:^|[^a-z])(?:generate[_-]?image|image[_-]?gen(?:eration)?|text[_-]?to[_-]?image|txt2img|img2img|dall[_-]?e|imagen|flux|midjourney|seedream|jimeng|wanx|cogview|kolors|stable[_-]?diffusion|comfyui|recraft|ideogram|nano[_-]?banana|doubao[_-]?image)(?:$|[^a-z])/iu
const BROAD_MAX_DIM = 256

/**
 * Read the canvas size and the PNG targets of a hand-written drawing script.
 * Handles the two shapes that actually appear in real sessions: literal
 * dimensions and module-level constants, with `Path(...)/"dir"` variables for
 * the output folder.
 */
function parseScript(body) {
  let width = 0
  let height = 0
  const literal = /Image\.new\(\s*['"]RGBA['"]\s*,\s*\(\s*(\d{1,4})\s*,\s*(\d{1,4})\s*\)/u.exec(body)
  if (literal) {
    width = Number(literal[1])
    height = Number(literal[2])
  } else {
    const named = /Image\.new\(\s*['"]RGBA['"]\s*,\s*\(\s*([A-Za-z_]\w*)\s*,\s*([A-Za-z_]\w*)\s*\)/u.exec(body)
    if (named) {
      const constants = new RegExp(
        `\\b${named[1]}\\s*,\\s*${named[2]}\\s*=\\s*(\\d{1,4})\\s*,\\s*(\\d{1,4})`,
        'u',
      ).exec(body)
      if (constants) {
        width = Number(constants[1])
        height = Number(constants[2])
      }
    }
  }
  const dirs = Object.create(null)
  for (const match of body.matchAll(/(\w+)\s*=\s*Path\([^)]*\)\s*(?:\.[A-Za-z_]+\s*)*\/\s*["']([^"'\r\n]+)["']/gu)) {
    if (!match[2].includes('.')) dirs[match[1]] = match[2]
  }
  const targets = []
  for (const match of body.matchAll(/\.save\(\s*(\w+)\s*\/\s*["']([^"'\r\n]+?\.png)["']/gu)) {
    targets.push(dirs[match[1]] ? dirs[match[1]] + '/' + match[2] : match[2])
  }
  for (const match of body.matchAll(/\.save\(\s*(?:r|f)?\s*["']([^"'\r\n]+?\.png)["']/gu)) {
    targets.push(match[1])
  }
  return { width, height, targets }
}

const EMPTY_STATE = Object.freeze({
  v: STATE_VERSION,
  loose: false,
  turn: 0,
  armedBy: null,
  armedTurn: 0,
  working: false,
  stage: 'idle',
  percent: 0,
  renders: 0,
  latestRenderSeq: -1,
  turnActivity: false,
  primary: null,
  size: null,
  title: '',
  note: '',
  candidates: Object.freeze([]),
  looseCandidates: Object.freeze([]),
  assets: Object.freeze([]),
  activeKey: null,
  calls: Object.freeze({}),
  callOrder: Object.freeze([]),
  evidence: Object.freeze([]),
  lastSeq: -1,
})

/** Text of one tool result, flattened from its content blocks. */
function resultText(message) {
  const content = message && message.content
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  let text = ''
  for (const block of content) {
    if (block && block.type === 'text' && typeof block.text === 'string') {
      text += (text === '' ? '' : '\n') + block.text
    }
  }
  return text
}

/** Argument object of a tool call, whether the executor logged a string or an object. */
function callArguments(raw) {
  if (raw && typeof raw === 'object') return raw
  if (typeof raw !== 'string' || raw === '') return {}
  try {
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
}

/** The command / code / script body a tool call carries, if any. */
function commandText(args) {
  for (const key of ['command', 'cmd', 'code', 'script', 'shell']) {
    const value = args[key]
    if (typeof value === 'string' && value !== '') return value
  }
  return ''
}

/** A file body a writing tool carries (the model hand-writing a draw script). */
function contentText(args) {
  for (const key of ['content', 'text', 'source']) {
    const value = args[key]
    if (typeof value === 'string' && value !== '') return value
  }
  return ''
}

/**
 * Whether this call's body is plausibly a drawing script rather than prose,
 * a test fixture or a document that merely quotes `.save('x.png')`.
 * A shell command body always qualifies; a written file must be a script.
 */
function isScriptContext(args, command) {
  if (command !== '') return true
  const written = String(args.file_path ?? args.path ?? '')
  return /\.(?:py|ps1|sh|bat|cmd)$/iu.test(written)
}

/** The CLI's own JSON report, which names the absolute output and the size. */
function cliReport(text) {
  return cliReports(text)[0] ?? null
}

function cliReports(text) {
  return String(text ?? '').split('\n').flatMap(line => {
    const trimmed = line.trim()
    if (!trimmed.startsWith('{') || !trimmed.endsWith('}')) return []
    try {
      const parsed = JSON.parse(trimmed)
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? [parsed] : []
    } catch { return [] }
  })
}

/** Every `.png` mentioned by a command, in source order. */
function pngsIn(text) {
  const found = []
  const re = /[^\s"'`,;()]+\.png/giu
  let match
  while ((match = re.exec(text)) !== null) found.push(match[0])
  return found
}

/** Basename of a path with either separator. */
function basenameOf(path) {
  const normalized = String(path || '').replace(/\\/g, '/')
  return normalized.slice(normalized.lastIndexOf('/') + 1)
}

/** Stable per-asset key. */
function keyOf(path) {
  const raw = String(path || '')
  const value = raw.replace(/\\/g, '/')
  return raw.includes('\\') || /^[a-z]:\//iu.test(value) || value.startsWith('//') ? value.toLowerCase() : value
}

/** Normalize paths for comparing CLI option values without filesystem access. */
function comparablePath(path) {
  const raw = String(path || '')
  const value = raw.replace(/\\/g, '/').replace(/\/+$/u, '')
  return raw.includes('\\') || /^[a-z]:\//iu.test(value) || value.startsWith('//') ? value.toLowerCase() : value
}

function parseSpecWrite(args, body) {
  const filePath = String(args.file_path ?? args.path ?? '')
  if (filePath === '' || body === '') return null
  if (/\.json$/iu.test(filePath)) {
    try {
      const parsed = JSON.parse(body)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null
      if (
        (Array.isArray(parsed.region_edits) && parsed.region_edits.length > 0) ||
        (Array.isArray(parsed.row_edits) && parsed.row_edits.length > 0)
      ) {
        const title = basenameOf(filePath).replace(/\.json$/iu, '') || 'Pixel Art'
        return { filePath, title, size: null }
      }
      if (parsed.version !== 1) return null
      if (parsed.kind === 'grid' && Array.isArray(parsed.rows) && parsed.rows.length > 0 && parsed.palette && typeof parsed.palette === 'object' && !Array.isArray(parsed.palette)) {
        const inferred = typeof parsed.rows[0] === 'string' && parsed.rows[0].length > 0 ? [parsed.rows[0].length, parsed.rows.length] : null
        const size = validDimensions(parsed.size) ? parsed.size : validDimensions(inferred) ? inferred : null
        const title = basenameOf(filePath).replace(/\.json$/iu, '') || 'Pixel Art'
        return { filePath, title, size }
      }
      if (parsed.kind === 'draw' && validDimensions(parsed.size) && Array.isArray(parsed.operations)) {
        const title = basenameOf(filePath).replace(/\.json$/iu, '') || 'Pixel Art'
        return { filePath, title, size: parsed.size }
      }
    } catch {
      return null
    }
    return null
  }
  if (/\.py$/iu.test(filePath) && /(?:from\s+pixel_art\s+import\s+Canvas\b|["']kind["']\s*:\s*["'](?:grid|draw)["'])/u.test(body)) {
    const title = basenameOf(filePath).replace(/\.py$/iu, '').replace(/^(?:make|build|gen|generate)[_-]/iu, '') || 'Pixel Art'
    return { filePath, title, size: null }
  }
  return null
}

function toolkitInvocations(command) {
  const segments = []
  let start = 0
  let quote = ''
  for (let i = 0; i < String(command).length; i += 1) {
    const char = command[i]
    if (quote) {
      if (char === quote && command[i - 1] !== '\\') quote = ''
      continue
    }
    if (char === '"' || char === "'") { quote = char; continue }
    if (char === ';' || char === '\n' || (char === '&' && command[i + 1] === '&')) {
      segments.push(command.slice(start, i))
      if (char === '&') i += 1
      start = i + 1
    }
  }
  segments.push(command.slice(start))
  const vars = Object.create(null)
  const expandVars = value =>
    String(value).replace(/\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)/gu, (match, braced, bare) => {
      const key = (braced || bare).toLowerCase()
      return Object.hasOwn(vars, key) ? vars[key] : match
    })
  const found = []
  for (const segment of segments) {
    const trimmed = segment.trim()
    const assignMatch = /^(?:\$([A-Za-z_]\w*)\s*=\s*|(?:export\s+)?([A-Za-z_]\w*)=)(?:"([^"\r\n]*)"|'([^'\r\n]*)'|([^\s"';&|]+))\s*$/u.exec(trimmed)
    if (assignMatch) {
      const varName = (assignMatch[1] || assignMatch[2]).toLowerCase()
      const rawVal = assignMatch[3] ?? assignMatch[4] ?? assignMatch[5] ?? ''
      vars[varName] = expandVars(rawVal)
      continue
    }
    const tokens = [...segment.matchAll(/(?:[^\s"';&|]*="[^"]*"|[^\s"';&|]*='[^']*'|"[^"\n]*"|'[^'\n]*'|[^\s"';&|]+)/gu)]
      .map(m => expandVars(m[0].replace(/["']/gu, '')))
    const scriptIndex = tokens.findIndex(token => /(?:^|[\\/])(?:pixel_art|asset_toolkit)\.py$/iu.test(token) || /(?:^|[\\/])pixelart$/iu.test(token))
    if (scriptIndex < 0) continue
    const script = tokens[scriptIndex]
    const isPython = value => /^(?:python(?:\d+(?:\.\d+)*)?(?:\.exe)?|py(?:\.exe)?|\$py|\$python)$/iu.test(String(value).split(/[\\/]/u).pop())
    const python = /(?:^|[\\/])pixelart$/iu.test(script) || tokens.slice(0, scriptIndex).some(isPython)
    if (!python) continue
    const subcommand = tokens[scriptIndex + 1]
    if (!['render', 'patch-grid', 'preview', 'inspect', 'deliver', 'rebuild'].includes(subcommand)) continue
    const options = tokens.slice(scriptIndex + 2)
    if (options.some(token => token === '-h' || token === '--help')) continue
    const option = name => {
      const i = options.findIndex(token => token === name || token.startsWith(name + '='))
      if (i < 0) return null
      return options[i].includes('=') ? options[i].slice(options[i].indexOf('=') + 1) : options[i + 1] || null
    }
    const outPath = (subcommand === 'patch-grid' ? option('--render-out') : null) || option('--out')
    const previewPath = option('--preview')
    found.push({ subcommand, outPath: typeof outPath === 'string' && /\.png$/iu.test(outPath) ? outPath : null, previewPath: typeof previewPath === 'string' && /\.png$/iu.test(previewPath) ? previewPath : null })
  }
  return found
}

function failedResult(message, text) {
  const exitCode = /\[exit code:\s*(-?\d+)\]/iu.exec(text)
  return message?.isError === true || /\b(?:timed? out|killed|terminated)\b/iu.test(text) || Boolean(exitCode && Number(exitCode[1]) !== 0)
}

/** Whether a path is a preview/zoom derivative rather than a native 1× asset. */
function isAuxiliary(path, description) {
  const name = basenameOf(path)
  if (name === '') return true
  if (AUX_NAME_RE.test(name)) return true
  if (typeof description === 'string' && description !== '' && AUX_DESC_RE.test(description)) return true
  return false
}

/** Human title from a PNG path. */
function titleOf(path) {
  const leaf = basenameOf(path).replace(/\.png$/iu, '')
  return leaf === '' ? 'Pixel Art' : leaf
}

/** Cap a diagnostic string so projection state stays small. */
function clip(text, limit = 96) {
  const value = String(text ?? '').replace(/\s+/gu, ' ').trim()
  return value.length > limit ? value.slice(0, limit - 1) + '…' : value
}

/** Append one evidence entry, keeping the most recent few. */
function withEvidence(state, seq, kind, detail) {
  const entry = { seq, kind, detail: clip(detail) }
  const evidence = [...state.evidence, entry].slice(-EVIDENCE_MEMORY)
  return { ...state, evidence }
}

/** Remember one call id → kind, bounded. */
function rememberCall(state, callId, record) {
  if (callId === '' || callId === undefined) return state
  const calls = { ...state.calls, [callId]: record }
  let callOrder = [...state.callOrder.filter(id => id !== callId), callId]
  while (callOrder.length > CALL_MEMORY) {
    const index = callOrder.findIndex(id => calls[id]?.kind !== 'toolkit' && calls[id]?.kind !== 'script' && calls[id]?.kind !== 'write')
    const drop = callOrder[index < 0 ? 0 : index]
    callOrder.splice(index < 0 ? 0 : index, 1)
    delete calls[drop]
  }
  return { ...state, calls, callOrder }
}

/** Promote a PNG to primary, keeping the asset list in step. */
function withPrimary(state, path, size, percent, stage, seq) {
  const primary = String(path)
  const key = keyOf(primary)
  const normalizedPrior = String(state.primary || '').replace(/\\/g, '/')
  const priorRelativeKey = state.primary && !/^(?:[a-z]:\/|\/)/iu.test(normalizedPrior) && basenameOf(state.primary) === basenameOf(primary) ? keyOf(state.primary) : null
  const dimensions =
    Array.isArray(size) && validDimensions(size) ? [Number(size[0]), Number(size[1])] : (keyOf(state.primary || '') === key || priorRelativeKey ? state.size : null)
  const title = state.title !== '' && (keyOf(state.primary || '') === key || priorRelativeKey) ? state.title : titleOf(primary)
  const asset = {
    key,
    primary,
    title,
    width: dimensions ? dimensions[0] : null,
    height: dimensions ? dimensions[1] : null,
    percent,
    stage,
    renders: state.renders,
    seq,
  }
  const assets = [...state.assets.filter(entry => entry.key !== key && entry.key !== priorRelativeKey), asset].slice(-12)
  return { ...state, primary, size: dimensions ?? null, title, assets, activeKey: key, turnActivity: true }
}

function validDimensions(size) {
  return Array.isArray(size) && size.length === 2 && size.every(n => Number.isInteger(n) && n > 0 && n <= 8192) && size[0] * size[1] <= 16777216
}

function validAsset(asset) {
  const hasSize = asset && asset.width !== null && asset.height !== null
  return Boolean(asset && typeof asset === 'object' && !Array.isArray(asset) && typeof asset.key === 'string' && asset.key !== '' && typeof asset.primary === 'string' && Number.isInteger(asset.renders) && asset.renders >= 0 && Number.isInteger(asset.percent) && asset.percent >= 0 && asset.percent <= 100 && (hasSize ? validDimensions([asset.width, asset.height]) : asset.width === null && asset.height === null))
}

function validCallMap(calls, order) {
  return Boolean(calls && typeof calls === 'object' && !Array.isArray(calls) && Object.keys(calls).length <= CALL_MEMORY && Array.isArray(order) && order.length <= CALL_MEMORY && new Set(order).size === order.length && order.every(id => typeof id === 'string' && Object.hasOwn(calls, id) && calls[id] && typeof calls[id] === 'object' && typeof calls[id].kind === 'string') && Object.keys(calls).every(id => order.includes(id)))
}

/** Note a PNG seen during the turn without promoting it. */
function withCandidate(state, path, seq, detail) {
  const normalized = String(path).replace(/\\/g, '/')
  if (state.candidates.includes(normalized)) return state
  const candidates = [...state.candidates, normalized].slice(-8)
  if (state.primary !== null) return { ...state, candidates }
  return withEvidence({ ...state, candidates }, seq, 'candidate', detail + ' ' + basenameOf(normalized))
}

/** Progress bookkeeping: monotonic percent, latest stage. */
function bump(state, percent, stage, note) {
  const next = Math.max(state.percent, Math.min(99, percent))
  const active = state.assets.find(entry => entry.key === state.activeKey)
  const assets = active ? state.assets.map(entry => entry.key === state.activeKey ? { ...entry, percent: next, stage: stage ?? entry.stage, renders: state.renders } : entry) : state.assets
  return {
    ...state,
    assets,
    percent: next,
    stage: stage ?? state.stage,
    note: note === undefined ? state.note : note,
    working: true,
  }
}

/** Arm on intent without showing progress. The first cause is the one reported. */
function arm(state, by, seq, detail) {
  const first = state.armedBy === null
  if (!first && state.armedTurn === state.turn) return state
  const armed = {
    ...state,
    armedBy: first ? by : state.armedBy,
    armedTurn: state.turn,
    stage: state.stage === 'idle' ? 'armed' : state.stage,
  }
  return withEvidence(armed, seq, (first ? 'arm:' : 're-arm:') + by, detail)
}

/** Initial state for an empty log. */
export function initState(loose = false) {
  return loose ? { ...EMPTY_STATE, loose: true } : EMPTY_STATE
}

/** Lenient checkpoint upgrade: accept only a plausible pixelArt row, else start empty. */
function normalizeState(raw) {
  if (!raw || typeof raw !== 'object' || raw.v !== STATE_VERSION) return EMPTY_STATE
  return {
    ...EMPTY_STATE,
    ...raw,
    candidates: Array.isArray(raw.candidates) ? raw.candidates.slice(-8) : [],
    assets: Array.isArray(raw.assets) ? raw.assets.slice(-12) : [],
    looseCandidates: Array.isArray(raw.looseCandidates) ? raw.looseCandidates.filter(item => item && typeof item.scriptPath === 'string' && typeof item.target === 'string' && validDimensions([item.width, item.height]) && Number.isInteger(item.turn)).slice(-8) : [],
    calls: raw.calls && typeof raw.calls === 'object' && !Array.isArray(raw.calls) ? raw.calls : {},
    callOrder: Array.isArray(raw.callOrder) ? raw.callOrder.filter(id => typeof id === 'string').slice(-CALL_MEMORY) : [],
    evidence: Array.isArray(raw.evidence) ? raw.evidence.slice(-EVIDENCE_MEMORY) : [],
  }
}

function sameViewFields(a, b) {
  return (
    a.loose === b.loose &&
    a.turn === b.turn &&
    a.armedBy === b.armedBy &&
    a.working === b.working &&
    a.stage === b.stage &&
    a.percent === b.percent &&
    a.renders === b.renders &&
    a.primary === b.primary &&
    a.size === b.size &&
    a.title === b.title &&
    a.note === b.note &&
    a.activeKey === b.activeKey &&
    a.assets === b.assets &&
    a.evidence === b.evidence &&
    a.candidates === b.candidates
  )
}

function commitState(prev, next) {
  if (next === prev) return prev
  if (sameViewFields(prev, next)) VIEW_CACHE.set(next, viewOf(prev))
  return next
}

function isCleanUnarmed(state) {
  return (
    state.armedBy === null &&
    !state.turnActivity &&
    !state.working &&
    state.stage === 'idle' &&
    state.percent === 0 &&
    state.renders === 0 &&
    state.primary === null &&
    state.note === '' &&
    state.assets.length === 0 &&
    state.candidates.length === 0 &&
    state.looseCandidates.length === 0 &&
    state.evidence.length === 0 &&
    Object.keys(state.calls).length === 0
  )
}

/** One committed Session event → next state. Returns the same reference when uninterested. */
export function applyEvent(state, event) {
  if (!event || typeof event.type !== 'string') return state
  if (Number.isFinite(event.seq) && event.seq <= state.lastSeq) return state
  const seq = Number.isFinite(event.seq) ? event.seq : state.lastSeq
  const data = event.data || {}

  switch (event.type) {
    case 'turn/start': {
      const turn = Number.isFinite(data.turn) ? data.turn : state.turn + 1
      if (turn === state.turn || isCleanUnarmed(state)) return state
      // A new turn hides the dock pill again (stage 'idle'); completed assets
      // stay in `assets`, so the pane keeps every previous revision.
      return {
        ...state,
        turn,
        turnActivity: false,
        working: false,
        stage: 'idle',
        percent: 0,
        renders: 0,
        latestRenderSeq: -1,
        note: '',
        lastSeq: seq,
      }
    }

    case 'user/message': {
      const source = data.source || {}
      if (source.kind !== 'skill-invocation' || source.name !== SKILL_NAME) return state
      return commitState(state, { ...arm(state, 'skill-invocation', seq, 'user typed /' + SKILL_NAME), lastSeq: seq })
    }

    case 'tool/call': {
      const name = String(data.name || '')
      const args = callArguments(data.arguments)
      const callId = String(data.callId ?? '')
      const command = commandText(args)

      // 1) Model invokes the Skill through the `skill` tool.
      if (name === 'skill' && args.name === SKILL_NAME) {
        const next = rememberCall(arm(state, 'skill-tool', seq, 'skill tool call'), callId, { kind: 'skill' })
        return commitState(state, { ...next, lastSeq: seq })
      }

      // 2) The Skill toolkit actually executed.
      if (command !== '' && SKILL_CLI_RE.test(command)) {
        const invocations = toolkitInvocations(command)
        if (invocations.length === 0) {
          if (state.armedBy !== null && callId !== '' && !['read', 'grep', 'read_image'].includes(name)) {
            const next = rememberCall(state, callId, { kind: 'execution', seq, executor: name, background: /\b(?:start|background)\b/iu.test(name) || args.background === true })
            return commitState(state, { ...next, lastSeq: seq })
          }
          return state
        }
        let next = arm(state, 'skill-cli', seq, clip(command, 72))
        for (const invocation of invocations) {
          if (invocation.subcommand === 'rebuild') next = bump(next, 94, 'rebuilding', 'running the deterministic rebuild check')
          else if (invocation.subcommand === 'deliver') next = bump(next, 88, 'delivering', 'running the delivery check')
          else if (invocation.subcommand === 'inspect') next = bump(next, 72, 'inspecting', 'measuring the rendered PNG')
          else if (invocation.subcommand === 'render') {
            next = { ...next, renders: next.renders + 1, turnActivity: true }
            next = bump(next, next.renders <= 1 ? 46 : Math.min(88, 52 + next.renders * 7), next.renders <= 1 ? 'rendering' : 'revising', 'rendering the native 1× PNG')
          } else if (invocation.subcommand === 'patch-grid') {
            if (invocation.outPath !== null) {
              next = { ...next, renders: next.renders + 1, turnActivity: true }
              next = bump(next, next.renders <= 1 ? 46 : Math.min(88, 52 + next.renders * 7), next.renders <= 1 ? 'rendering' : 'revising', 'patching & rendering the 1× PNG')
            } else {
              next = { ...next, turnActivity: true }
              next = bump(next, Math.max(next.percent, 35), 'revising', 'patching the grid spec')
            }
          } else if (invocation.subcommand === 'preview') next = bump(next, Math.max(next.percent, 74), 'inspecting', 'rendering preview sheet')
        }
        if (invocations.some(invocation => invocation.subcommand === 'render' || (invocation.subcommand === 'patch-grid' && invocation.outPath !== null))) next = { ...next, latestRenderSeq: seq }
        next = rememberCall(next, callId, { kind: 'toolkit', seq, executor: name, invocations, background: /\b(?:start|background)\b/iu.test(name) || args.background === true })
        return commitState(state, { ...next, lastSeq: seq })
      }

      if (command !== '' && !['read', 'grep', 'read_image'].includes(name)) {
        if (state.loose && !IMAGE_GEN_TOOL_RE.test(name)) {
          const body = command
          const inline = PIXEL_PRIMITIVE_RE.test(body) ? parseScript(body) : null
          const saved = state.looseCandidates.find(candidate => body.includes(candidate.scriptPath))
          const script = saved || (inline && inline.targets.length ? { ...inline, scriptPath: null, target: inline.targets.find(path => !isAuxiliary(path)) } : null)
          if (script && script.target && script.width > 0 && script.height > 0 && script.width <= BROAD_MAX_DIM && script.height <= BROAD_MAX_DIM) {
            let next = arm(state, 'script-fingerprint', seq, clip(body, 72))
            next = bump({ ...next, renders: next.renders + 1, turnActivity: true }, 34, 'rendering', 'hand-written pixel script')
            next = rememberCall(next, callId, { kind: 'loose-script', seq, executor: name, target: script.target, size: [script.width, script.height], background: args.background === true })
            return commitState(state, { ...next, lastSeq: seq })
          }
        }
        if (callId === '') return state
        const next = rememberCall(state, callId, { kind: 'execution', seq, executor: name, background: /\b(?:start|background)\b/iu.test(name) || args.background === true })
        return commitState(state, { ...next, lastSeq: seq })
      }

      // 3) Inspection calls: never a primary, but they are real progress.
      if (name === 'read_image' || name === 'read') {
        if (state.armedBy === null || !state.turnActivity) return state
        const path = typeof args.file_path === 'string' ? args.file_path : typeof args.path === 'string' ? args.path : ''
        if (!/\.png$/iu.test(path)) return state
        const inspecting = basenameOf(path)
        const zoomish = /zoom|crop|detail|preview/iu.test(inspecting)
        return commitState(state, {
          ...bump(state, zoomish ? 84 : Math.min(80, 60 + state.renders * 5), 'inspecting', 'AI 审图：' + inspecting),
          lastSeq: seq,
        })
      }

      // 4) Presenting: the deliverables event carries the authoritative paths.
      if (name === 'present') {
        if (state.armedBy === null && !state.loose) return state
        if (callId === '') return state
        return commitState(state, { ...rememberCall(state, callId, { kind: 'present', seq }), lastSeq: seq })
      }

      // 5) Inside an armed Session, writing a pixel-art spec JSON/builder immediately surfaces progress,
      //    and script PNG writes are remembered as candidates only.
      if (state.armedBy !== null) {
        const writtenBody = command === '' ? contentText(args) : ''
        const specWrite = writtenBody !== '' ? parseSpecWrite(args, writtenBody) : null
        if (specWrite !== null) {
          let next = {
            ...state,
            turnActivity: true,
            title: state.primary === null || state.title === '' ? specWrite.title : state.title,
            size: state.primary === null && specWrite.size ? specWrite.size : state.size,
          }
          next = bump(
            next,
            next.renders === 0 ? 25 : Math.max(next.percent, 25),
            next.renders === 0 ? 'spec' : 'revising',
            (next.renders === 0 ? '生成规格：' : '更新规格：') + basenameOf(specWrite.filePath),
          )
          next = rememberCall(next, callId, { kind: 'write' })
          return commitState(state, { ...next, lastSeq: seq })
        }
        const body = command !== '' ? command : isScriptContext(args, command) ? writtenBody : ''
        if (body !== '' && RENDER_CMD_RE.test(body)) {
          let next = rememberCall(state, callId, { kind: 'write' })
          for (const png of pngsIn(body)) next = isAuxiliary(png) ? next : withCandidate(next, png, seq, 'script writes')
          return commitState(state, { ...next, lastSeq: seq })
        }
      }

      // Loose-tier writes become candidates until execution or presentation proves them.
      if (state.armedBy === null && state.loose && !IMAGE_GEN_TOOL_RE.test(name)) {
        const body = command !== '' ? command : isScriptContext(args, command) ? contentText(args) : ''
        if (body !== '' && PIXEL_PRIMITIVE_RE.test(body) && /\.png/iu.test(body)) {
          const script = parseScript(body)
          const target = script.targets.find(path => !isAuxiliary(path))
          if (
            target !== undefined &&
            script.width > 0 &&
            script.height > 0 &&
            script.width <= BROAD_MAX_DIM &&
            script.height <= BROAD_MAX_DIM
          ) {
            const scriptPath = String(args.file_path ?? args.path ?? '')
            const candidate = { scriptPath, target, width: script.width, height: script.height, turn: state.turn }
            const looseCandidates = [...state.looseCandidates.filter(item => item.scriptPath !== scriptPath), candidate].slice(-8)
            let next = { ...state, looseCandidates }
            next = withCandidate(next, target, seq, 'loose script writes')
            next = rememberCall(next, callId, { kind: 'loose-write', seq })
            return commitState(state, { ...next, lastSeq: seq })
          }
        }
      }
      return state
    }

    case 'tool/result': {
      const message = data.message || {}
      const callId = String(
        (message.source && message.source.callId !== undefined ? message.source.callId : undefined) ??
          message.toolCallId ??
          data.callId ??
          '',
      )
      const tracked = state.calls[callId]
      const text = resultText(message)
      let next = state
      if (callId !== '' && tracked !== undefined) {
        const calls = { ...state.calls }
        delete calls[callId]
        next = { ...state, calls, callOrder: state.callOrder.filter(id => id !== callId) }
      }
      const isFailure = failedResult(message, text)
      const isBackgroundLaunch = !isFailure && /(?:started (?:in )?background|process started|running in background|background job started)/iu.test(text)
      if (isFailure) {
        const relevantFailure = (tracked && ['toolkit', 'script', 'loose-script'].includes(tracked.kind)) || (state.armedBy !== null && (state.turnActivity || state.armedTurn === state.turn))
        if (!relevantFailure) return tracked !== undefined ? commitState(state, { ...next, lastSeq: seq }) : state
        return commitState(state, { ...next, note: ERROR_RETRY_NOTE, lastSeq: seq })
      }
      if (isBackgroundLaunch) {
        return tracked !== undefined ? commitState(state, { ...next, lastSeq: seq }) : state
      }
      // The marker is authoritative wherever it appears, but only inside an
      // armed Session it may create one; outside, the marker itself arms.
      const markers = []
      MARKER_RE.lastIndex = 0
      let markerMatch
      while ((markerMatch = MARKER_RE.exec(text)) !== null) {
        try {
          const parsed = JSON.parse(markerMatch[1])
          if (parsed && typeof parsed === 'object' && typeof parsed.stage === 'string') markers.push(parsed)
        } catch {
          /* ignore malformed marker */
        }
      }
      if (markers.length > 0 && tracked && ['toolkit', 'script', 'execution', 'loose-script'].includes(tracked.kind) && !['read', 'grep', 'read_image'].includes(tracked.executor)) {
        let armed = next
        if (armed.armedBy === null) armed = arm(armed, 'marker', seq, 'stdout marker')
        for (const marker of markers) {
          const primary = typeof marker.primary === 'string' ? marker.primary : null
          const size = validDimensions(marker.size) ? marker.size : null
          const skillStage = marker.stage
          if (skillStage === 'render' || skillStage === 'revise') {
            if (tracked.kind !== 'loose-script' && (!tracked.invocations || !tracked.invocations.some(invocation => invocation.subcommand === 'render'))) armed = { ...armed, renders: armed.renders + 1, turnActivity: true }
            armed = bump(armed, armed.renders <= 1 ? 52 : Math.min(88, 56 + armed.renders * 7), armed.renders <= 1 ? 'rendering' : 'revising', '')
          } else if (skillStage === 'inspect') {
            armed = bump(armed, 80, 'inspecting', '')
          } else if (skillStage === 'deliver' || skillStage === 'rebuild') {
            armed = bump(armed, 96, 'delivering', '')
          }
          if (primary !== null && /\.png$/iu.test(primary) && !isAuxiliary(primary, marker.title)) {
            armed = withPrimary(armed, primary, size, armed.percent, armed.stage, seq)
          }
        }
        return commitState(state, { ...withEvidence(armed, seq, 'marker', markers.map(m => m.stage).join(',')), turnActivity: true, lastSeq: seq })
      }
      if (tracked && tracked.kind === 'toolkit' && !tracked.background) {
        const invocations = (tracked.invocations || []).filter(item => item.subcommand === 'render' || item.subcommand === 'patch-grid')
        const reports = cliReports(text)
        for (let index = 0; index < invocations.length; index += 1) {
          const invocation = invocations[index]
          const report = reports[index] || (invocations.length === 1 ? cliReport(text) : null)
          const reported = report && [report.render_output, report.output, report.png_path, report.path].find(value => typeof value === 'string' && /\.png$/iu.test(value))
          const size = report && validDimensions(report.size) ? report.size : null
          const wasPreview = path => typeof path === 'string' && invocation.previewPath && comparablePath(invocation.previewPath) === comparablePath(path)
          const resolvedOut = typeof reported === 'string' && !wasPreview(reported) && !isAuxiliary(reported) ? reported : (typeof invocation.outPath === 'string' && !wasPreview(invocation.outPath) ? invocation.outPath : null)
          if (invocation.subcommand === 'patch-grid' && invocation.outPath === null && resolvedOut !== null) {
            next = { ...next, renders: next.renders + 1, turnActivity: true, latestRenderSeq: tracked.seq }
            next = bump(next, next.renders <= 1 ? 46 : Math.min(88, 52 + next.renders * 7), next.renders <= 1 ? 'rendering' : 'revising', 'patching & rendering the 1× PNG')
          }
          if (tracked.seq < next.latestRenderSeq) continue
          if (resolvedOut !== null) next = withPrimary(next, resolvedOut, size, next.percent, next.stage, seq)
        }
        if (next.note === ERROR_RETRY_NOTE) next = { ...next, note: '' }
        return commitState(state, { ...next, lastSeq: seq })
      }
      if (tracked && tracked.kind === 'execution' && !tracked.background && state.armedBy !== null && !['read', 'grep', 'read_image'].includes(tracked.executor)) {
        const renderReports = cliReports(text).filter(
          report => {
            const pngOut = typeof report.render_output === 'string' ? report.render_output : report.output
            return (
              typeof pngOut === 'string' &&
              /\.png$/iu.test(pngOut) &&
              !isAuxiliary(pngOut) &&
              validDimensions(report.size) &&
              typeof report.rgba_sha256 === 'string' &&
              /^[0-9a-f]{64}$/iu.test(report.rgba_sha256)
            )
          },
        )
        if (renderReports.length > 0 && tracked.seq >= next.latestRenderSeq) {
          for (const report of renderReports) {
            const pngOut = typeof report.render_output === 'string' ? report.render_output : report.output
            next = { ...next, renders: next.renders + 1, turnActivity: true, latestRenderSeq: tracked.seq }
            next = bump(
              next,
              next.renders <= 1 ? 46 : Math.min(88, 52 + next.renders * 7),
              next.renders <= 1 ? 'rendering' : 'revising',
              'rendering the native 1× PNG',
            )
            next = withPrimary(next, pngOut, report.size, next.percent, next.stage, seq)
          }
          if (next.note === ERROR_RETRY_NOTE) next = { ...next, note: '' }
          return commitState(state, { ...next, lastSeq: seq })
        }
      }
      if (tracked?.kind === 'loose-script' && !tracked.background) {
        next = withPrimary(next, tracked.target, tracked.size, next.percent, next.stage, seq)
        if (next.note === ERROR_RETRY_NOTE) next = { ...next, note: '' }
        return commitState(state, { ...next, lastSeq: seq })
      }
      return tracked !== undefined ? commitState(state, { ...next, lastSeq: seq }) : state
    }

    case 'deliverables/presented': {
      const hasCurrentLooseCandidate = state.looseCandidates.some(candidate => candidate.turn === state.turn)
      if (state.armedBy === null && !state.loose || state.armedTurn !== state.turn && !state.turnActivity && !hasCurrentLooseCandidate) return state
      const files = (Array.isArray(data.files) ? data.files : []).filter(
        file => file && typeof file.path === 'string' && /\.png$/iu.test(file.path),
      )
      if (files.length === 0) return state
      const usable = files.filter(file => !isAuxiliary(file.path, file.description))
      if (usable.length === 0) {
        return commitState(state, { ...withEvidence(state, seq, 'present:preview-only', files.map(f => basenameOf(f.path)).join(' ')), lastSeq: seq })
      }
      const activeKey = state.activeKey
      const looseMatch = state.loose ? usable.find(file => state.looseCandidates.some(candidate => candidate.turn === state.turn && (keyOf(candidate.target) === keyOf(file.path) || (!/^(?:[a-z]:\/|\/)/iu.test(String(candidate.target).replace(/\\/g, '/')) && basenameOf(candidate.target) === basenameOf(file.path))))) : null
      const match = looseMatch ?? usable.find(file => keyOf(file.path) === activeKey) ??
        (state.turnActivity && state.primary && basenameOf(state.primary) === basenameOf(usable[0].path) ? usable[0] : null) ??
        (state.primary === null && state.armedBy !== null && state.armedTurn === state.turn ? usable[0] : null)
      if (match === null) {
        return commitState(state, { ...withEvidence(state, seq, 'present:unmatched', files.map(f => basenameOf(f.path)).join(' ')), lastSeq: seq })
      }
      const note = typeof match.description === 'string' ? match.description : ''
      const candidate = state.looseCandidates.find(item => item.turn === state.turn && (keyOf(item.target) === keyOf(match.path) || basenameOf(item.target) === basenameOf(match.path)))
      let next = state.armedBy === null ? arm(state, 'script-fingerprint', seq, 'presented pixel script') : state
      next = withPrimary(next, match.path, candidate ? [candidate.width, candidate.height] : state.size, Math.max(next.percent, 95), 'delivered', seq)
      next = { ...next, turnActivity: true, percent: Math.max(next.percent, 95), working: true, stage: 'delivered', note: note === '' ? (next.note === ERROR_RETRY_NOTE ? '' : next.note) : clip(note, 140) }
      return commitState(state, { ...withEvidence(next, seq, 'present', basenameOf(match.path)), lastSeq: seq })
    }

    case 'turn/end': {
      const kind = data.reason && typeof data.reason === 'object' ? data.reason.kind : undefined
      const failed = kind !== undefined && kind !== 'completed'
      const stage = kind === 'error' ? 'error' : kind === 'cancelled' ? 'cancelled' : 'aborted'
      const terminalNote = kind === 'error' ? '本轮出错' : kind === 'cancelled' ? '本轮已取消' : '本轮已中止'
      if (!state.turnActivity) return state.working ? commitState(state, { ...state, working: false, lastSeq: seq }) : state
      if (state.primary === null) {
        // Armed but produced nothing: clear the turn so no empty bar remains.
        if (state.armedBy === null && state.working === false) return state
        return commitState(state, { ...state, working: false, stage: failed ? stage : 'idle', percent: 0, note: failed ? terminalNote : '', lastSeq: seq })
      }
      if (failed) {
        return commitState(state, {
          ...state,
          working: false,
          stage,
          note: terminalNote,
          assets: state.assets.map(entry => entry.key === state.activeKey ? { ...entry, stage, renders: state.renders } : entry),
          lastSeq: seq,
        })
      }
      const finalStage = state.stage === 'delivered' ? 'delivered' : 'done'
      return commitState(state, {
        ...state,
        working: false,
        stage: finalStage,
        percent: 100,
        assets: state.assets.map(entry =>
          entry.key === state.activeKey ? { ...entry, percent: 100, stage: finalStage, renders: state.renders } : entry,
        ),
        lastSeq: seq,
      })
    }

    default:
      return state
  }
}

/** Client view: exactly what the browser needs, nothing derived on the client. */
function viewOf(state) {
  const cached = VIEW_CACHE.get(state)
  if (cached) return cached
  const view = {
    revision: state.lastSeq,
    loose: state.loose === true,
    turn: state.turn,
    armedBy: state.armedBy,
    working: state.working,
    stage: state.stage,
    percent: state.percent,
    renders: state.renders,
    primary: state.primary,
    size: state.size,
    title: state.title,
    note: state.note,
    activeKey: state.activeKey,
    assets: state.assets,
    evidence: state.evidence,
    candidates: state.candidates,
  }
  VIEW_CACHE.set(state, view)
  return view
}

/** Minimal `{ parse }` schema shape the projection registry consumes. */
function schemaOf(parse) {
  return { parse }
}

/** One projection unit for one key; `loose` selects the optional second tier. */
function createDefinition(key, loose) {
  return {
    key,
    stateVersion: STATE_VERSION,
    stateSchema: schemaOf(value => {
      if (value === null || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error(key + ': checkpoint state must be an object')
      }
      if (value.v === STATE_VERSION && (
        !Array.isArray(value.assets) || value.assets.length > 12 || value.assets.some(asset => !validAsset(asset)) ||
        !Array.isArray(value.candidates) || value.candidates.length > 8 || value.candidates.some(path => typeof path !== 'string') ||
        !Array.isArray(value.looseCandidates) || value.looseCandidates.length > 8 || value.looseCandidates.some(item => !item || typeof item.scriptPath !== 'string' || typeof item.target !== 'string' || !validDimensions([item.width, item.height]) || !Number.isInteger(item.turn)) ||
        !validCallMap(value.calls, value.callOrder) || !Array.isArray(value.evidence) || value.evidence.length > EVIDENCE_MEMORY ||
        value.evidence.some(row => !row || typeof row !== 'object' || !Number.isInteger(row.seq) || typeof row.kind !== 'string' || typeof row.detail !== 'string') ||
        !Number.isInteger(value.turn) || value.turn < 0 || !Number.isInteger(value.renders) || value.renders < 0 || !Number.isInteger(value.percent) || value.percent < 0 || value.percent > 100 ||
        !VALID_STAGES.includes(value.stage) || (value.size !== null && !validDimensions(value.size)) ||
        (value.primary !== null && typeof value.primary !== 'string') || typeof value.title !== 'string' || typeof value.note !== 'string' ||
        typeof value.working !== 'boolean' || (value.armedBy !== null && typeof value.armedBy !== 'string') ||
        (value.activeKey !== null && typeof value.activeKey !== 'string') || !Number.isInteger(value.lastSeq) || value.lastSeq < -1
      )) throw new Error(key + ': malformed checkpoint state')
      const state = normalizeState(value)
      return loose ? { ...state, loose: true } : state
    }),
    init: () => initState(loose),
    apply: applyEvent,
    wire: {
      viewSchema: schemaOf(value => {
        if (!value || typeof value !== 'object' || Array.isArray(value) || !Number.isInteger(value.turn) || value.turn < 0 || !Number.isInteger(value.renders) || value.renders < 0 || !Number.isInteger(value.percent) || value.percent < 0 || value.percent > 100 || !VALID_STAGES.includes(value.stage) || (value.size !== null && !validDimensions(value.size)) || !Array.isArray(value.assets) || value.assets.length > 12 || value.assets.some(asset => !validAsset(asset)) || !Array.isArray(value.candidates) || value.candidates.length > 8 || value.candidates.some(path => typeof path !== 'string') || !Array.isArray(value.evidence) || value.evidence.length > EVIDENCE_MEMORY || value.evidence.some(row => !row || typeof row !== 'object' || !Number.isInteger(row.seq) || typeof row.kind !== 'string' || typeof row.detail !== 'string')) throw new Error(key + ': malformed wire view')
        return value
      }),
      view: viewOf,
      summary: false,
    },
  }
}

/**
 * Strict tier (default): only real Skill execution lights the UI up.
 * Registered as the `pixelArt` projection key.
 */
export const pixelArtProjection = createDefinition(PROJECTION_KEY, false)

/**
 * Optional loose tier: additionally recognises a hand-written small-canvas
 * pixel script. The UI opts in locally; the Host still computes the value.
 * Registered as the `pixelArtLoose` projection key.
 */
export const pixelArtLooseProjection = createDefinition(LOOSE_PROJECTION_KEY, true)
