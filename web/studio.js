import { updateWirePalette, wireChoices } from './wire-palette.js'
import { paintPanel } from './patchboard.js'
import { atPin, pinStatus, defaultWire, liftEnd, routeValid, connectionOps } from './wiring.js'
import {
  closeDevice,
  usableInventory,
  canOpenDevice,
  openDevicePair,
  openDevice,
  renderDevice,
} from './devices.js'
import { loadGameUI } from './game-ui.js'
import { Art, flag } from './art.js'
import { $, $$, esc, icon, types, popup, toast, close, copyText, tipEvent } from './ui.js'
import { View, modes } from './view.js'
import { SpriteBatch } from './sprite-batch.js'
import { arcInfo } from './turret.js'
import { pivotOf } from './transform.js'
import { openLayout } from './auto-layout.js'
import { installAnalysis } from './design-inspect.js'
import { installArrangement } from './arrange.js'
import { initPreferences } from './preferences.js'
import { installUpdates } from './updates.js'
import { editCircuit } from './circuit-tools.js'
import { call, changeScene, loadCatalog, waitForStudio, guard } from './client.js'
import { gestures, tools } from './gestures.js'
import { installReview } from './review.js'
import { installAnnotations } from './annotations.js'
import { imageDialog } from './textures.js'
import { fileData, pickFile } from './import-files.js'
import { importDialog, inspectCampaign, releaseCampaign } from './campaign.js'
import {
  initializePanels,
  renderLeft,
  renderRight,
  refreshLeft,
  minimap,
  clearArt,
  searchParts,
  objectSearch,
} from './panels.js'
import * as dlg from './dialogs.js'

const board = $('#board')
const agentWindow = document.documentElement.hasAttribute('data-agent')
if (agentWindow) {
  $('#loading').className = ''
  $('#loading').replaceChildren($('#loading-message'))
}
const motion = agentWindow ? null : (await import('./motion.js')).installMotion()
let frame = 0,
  viewTimer,
  lightTimer,
  lastMode = 'design',
  appliedFocus = 0
const art = new Art(() => {
  view.dirty = true
  draw()
})
const view = new View(board, art)
if (!agentWindow) view.batch = new SpriteBatch()
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)')
const app = {
  view,
  navigate,
  previewChange,
  syncPanels() {
    refreshLeft()
    renderRight()
    chrome()
    draw()
  },
  run,
  draw,
  refresh,
  select,
  edit,
  markIssue,
  generate: agentWindow ? null : generate,
  place,
  tool,
  action,
  mode,
  hint,
  expand,
  cancel,
  pin,
  chooseWire,
  liftWire,
  cancelWire,
  wireColor: '',
  paste,
  canPaste: () => !!(app.copying || app.scene?.clipboard),
  importFile,
  stow: dlg.stow,
  modules: dlg.modules,
  switchScope,
  getIds: () => [...view.selection],
  left: 'parts',
  right: 'inspect',
  toolName: 'select',
  crossing: false,
  prefab: null,
  busy: false,
  snap: true,
  connecting: null,
  device: null,
}
const modeIcons = {
  design: 'layers-2',
  agent: 'scan-eye',
  wires: 'cable',
  rooms: 'square-dashed',
  paths: 'waypoints',
  clean: 'eye',
}
const modeKeys = { design: '', wires: 'C', rooms: '', paths: 'N', clean: 'P' }
const same = (a, b) => a.session === b.session && a.revision === b.revision
const windowId = agentWindow ? null : crypto.randomUUID()
let viewSequence = 0
let selectionKey
const pinButton = $('#agent-pin')
const syncReview = windowId && installReview(app, windowId)
const drawNotes = windowId && installAnnotations(app)
function showPin({ pinned }) {
  pinButton.hidden = !pinned
  if (pinned && pinButton.dataset.token !== pinned.token) {
    pinButton.dataset.token = pinned.token
    pinButton.querySelector('span').textContent = `已固定 ${pinned.count} 项`
  }
}
if (windowId) {
  app.pinSelection = async (ids) => {
    if (ids.join() !== app.getIds().join()) throw Error('选区已变化，请重新选择')
    await sendView(true)
  }
  pinButton.onclick = () => run(async () => {
    const token = pinButton.dataset.token
    await call('unpin', { ...guard(app.scene), token })
    if (pinButton.dataset.token === token) pinButton.hidden = true
  })
  window.addEventListener('pagehide', () => {
    if (!app.scene?.hasDocument) return
    fetch('/api', { method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'view', ...guard(app.scene), window: windowId, sequence: ++viewSequence, closed: true })
    }).catch(() => {})
  })
}
function notifyError(err) {
  if ($('#modal').open) {
    let box = $('.dialog-error')
    if (!box) {
      box = document.createElement('div')
      box.className = 'dialog-error'
      box.setAttribute('role', 'alert')
      $('.dialog-actions')?.before(box)
    }
    box.textContent = err.message
  } else toast(err.message, true)
}
async function run(fn) {
  try {
    return await fn()
  } catch (err) {
    notifyError(err)
    if (!(err.status || err instanceof SyntaxError)) console.warn(err)
  }
}
let settleTimer
function navigate() {
  app.autoFit = false
  drawMotion()
}
function previewChange() {
  view.dirty = true
  drawMotion()
}
function drawMotion() {
  view.navigating = true
  view.refine = true
  clearTimeout(settleTimer)
  settleTimer = setTimeout(() => {
    view.navigating = false
    draw()
  }, 110)
  draw()
}
let announceLighting = false
const lightStatus = $('#light-status')
function showLightStatus(busy) {
  if (lightStatus.hidden === !busy) return
  lightStatus.hidden = !busy
  $('[data-action=lighting]').setAttribute('aria-busy', String(busy))
}
function setLighting(enabled) {
  view.lighting = enabled
  if (!enabled && view.lightMap?.pending) view.lightMap = null
  announceLighting = enabled && !view.lightMap?.current(view)
  showLightStatus(enabled && (announceLighting || !!view.lightMap?.pending))
}
view.onLightError = (error) => {
  view.lightMap = null
  setLighting(false)
  if (view.selection.size === 1 && app.right === 'inspect') renderRight(true)
  chrome()
  draw()
  toast('灯光预览失败：' + error.message, true)
}
function draw() {
  if (!frame)
    frame = requestAnimationFrame(() => {
      frame = 0
      if (!view.scene?.hasDocument) return
      if (view.lighting) view.lightTime = performance.now() / 1000
      const motion = !document.hidden && !reduceMotion.matches
      if (motion !== (view.textTime != null)) view.refine = true
      view.textTime = motion ? performance.now() / 1000 : null
      view.animationTime = view.textTime ?? 0
      const announce = announceLighting && !view.lightMap?.current(view)
      announceLighting = false
      view.draw(announce ? 0 : lightStatus.hidden ? Infinity : 10)
      if (drawNotes) drawNotes()
      const preparing = view.lighting && (announce || !!view.lightMap?.pending)
      showLightStatus(preparing)
      const flowing = motion && (view.analysis?.animated || (!view.navigating && view.scrolling))
      if (preparing) draw()
      else if ((flowing || (view.lighting && view.lightMap?.animated)) && !lightTimer) {
        lightTimer = setTimeout(() => {
          lightTimer = null
          draw()
        }, 1000 / 30)
      }
      $('#percent').textContent =
        (view.zoom < 0.1 ? (view.zoom * 100).toFixed(1) : Math.round(view.zoom * 100)) + '%'
      const key = [
        view.cx,
        view.cy,
        view.zoom,
        view.w,
        view.h,
        view.mode,
        view.lighting,
        app.toolName,
        app.scene.revision,
        ...view.selection,
      ].join('/')
      if (app.lastView !== key) {
        minimap()
        app.lastView = key
        clearTimeout(viewTimer)
        if (windowId) {
          const selected = app.getIds().join()
          if (selectionKey !== selected) sendView().catch(() => {})
          else viewTimer = setTimeout(() => sendView().catch(() => {}), 190)
        }
      }
    })
}
function viewState() {
  return {
    rect: view.rect,
    size: [view.w, view.h],
    zoom: view.zoom,
    selected: app.getIds(),
    layers: { mode: view.mode, lighting: view.lighting, hidden: [...view.hidden] },
    tool: app.toolName,
  }
}
async function sendView(pin = false) {
  if (!app.scene?.hasDocument || !windowId) return
  const sequence = ++viewSequence
  const camera = viewState()
  selectionKey = camera.selected.join()
  const state = await call('view', { ...guard(app.scene), ...camera, window: windowId, sequence, pin })
  if (viewSequence === sequence && same(state, app.scene)) showPin(state)
}
function resize() {
  const r = board.getBoundingClientRect()
  const fit = !view.scene || app.autoFit
  view.resize(r.width, r.height, Math.min(2, devicePixelRatio))
  if (fit && view.scene?.hasDocument)
    view.fit(app.layout?.bounds || view.analysis?.bounds || view.scene.bounds, 0.055, 2)
  draw()
}
function hint(msg = '') {
  $('#hint').textContent = msg
  $('#hint').hidden = !msg
  $('#canvas-stamp').hidden = !!msg || view.mode === 'clean'
}
function chrome() {
  const s = app.scene
  view.allowGuides = app.toolName === 'select' && !app.device
  updateWirePalette(app)
  $('#mod-status').innerHTML =
    icon('package', 16) +
    '<span>已启用 ' +
    (app.catalog.packages.length - 1) +
    ' 个 Mod</span><i class="spacer"></i><code>' +
    esc(s.version) +
    '</code>'
  if (!s.hasDocument) {
    document.title = 'SubStudio'
    $('#doc-title').replaceChildren()
    return
  }
  const wiring =
    view.mode === 'wires' &&
    !agentWindow &&
    (app.toolName === 'wire' || app.device?.pane === 'pins' || app.device?.peerPane === 'pins')
  if (view.wiring !== wiring) {
    view.wiring = wiring
    view.dirty = true
  }
  if (view.movingWire !== app.connecting?.wireId) {
    view.movingWire = app.connecting?.wireId
    view.dirty = true
  }
  const linked = s.scope >= 0
  const parent = linked ? `<span class="doc-parent truncate">${esc(s.mainName)}.sub</span> › ` : ''
  const name = linked ? s.meta.name : s.mainName + '.sub'
  const title = linked ? s.mainName + '.sub › ' + name : s.mainName
  $('#doc-title').innerHTML =
    `${s.dirty ? '<b class="dot" title="有未保存的修改"></b>' : ''}${parent}<strong title="${esc(title)}">${esc(name)}</strong><span class="kind">${esc(types[s.kind])}</span>${icon('chevron-down', 15)}`
  document.title = (s.dirty ? '* ' : '') + title + ' · SubStudio'
  $('#canvas-stamp').textContent =
    view.mode === 'agent'
      ? 'AGENT  /  R' + s.revision + '   ·   ID + 坐标'
      : s.scope >= 0
        ? '关联艇  /  ' + s.meta.name
        : ''
  $('#canvas-stamp').hidden = !$('#hint').hidden || view.mode === 'clean'
  $('#counts').textContent =
    s.entities.length.toLocaleString('en-US') +
    ' 个对象' +
    (view.selection.size ? '  ·  已选 ' + view.selection.size : '  ·  ' + view.rooms.length + ' 个舱室')
  $('#step').innerHTML = icon('grid-2x2', 14) + view.activeStep + ' px'
  $('#step').title = view.mode === 'wires' ? '调整接线网格' : '调整吸附步长'
  const crossing = $('[data-action=crossing]')
  crossing.classList.toggle('active', app.crossing)
  crossing.setAttribute('aria-pressed', String(app.crossing))
  $('[data-action=grid]').classList.toggle('active', view.grid)
  $('[data-action=snap]').classList.toggle('active', app.snap)
  $('[data-action=snap]').setAttribute('aria-pressed', String(app.snap))
  $('[data-action=modes]').innerHTML =
    icon(modeIcons[view.mode], 15) + esc(modes[view.mode]) + icon('chevron-down', 14)
  const light = $('[data-action=lighting]')
  light.setAttribute('aria-pressed', String(view.lighting))
  light.classList.toggle('active', view.lighting)
  $('[data-action=clean]').classList.toggle('active', view.mode === 'clean')
  for (const b of $$('[data-tool]')) {
    const on = b.dataset.tool === app.toolName
    b.classList.toggle('active', on)
    b.setAttribute('aria-pressed', String(on))
  }
  $$('button[title]:not([aria-label])').forEach((b) => {
    if (!b.textContent.trim()) b.setAttribute('aria-label', b.title)
  })
}
function mode(next) {
  if (!modes[next]) throw Error('无效视图')
  const closedAnalysis = !!view.analysis
  app.draft?.close()
  app.clearAnalysis?.()
  app.layout?.close()
  if (view.transform && next !== view.mode) {
    app.resetDrag()
    view.transform = null
    renderRight(true)
  }
  if (view.mode !== next) {
    lastMode = view.mode
    view.mode = next
    if (app.device && (lastMode === 'clean' || next === 'clean')) renderDevice(app)
  }
  view.hover = null
  if (next === 'rooms') {
    view.hidden.delete('@Hull')
    view.hidden.delete('@Gap')
  }
  if (next === 'paths') view.hidden.delete('@WayPoint')
  if (next === 'wires') view.hidden.delete('@Wire')
  view.dirty = true
  if (app.left === 'layers') renderLeft()
  if (closedAnalysis) renderRight()
  chrome()
  draw()
}
function generate(target, rect) {
  if (app.busy || !app.scene.hasDocument) return
  if (app.layout) return tool('select')
  tool('generate')
  openLayout(
    app,
    target || (view.mode === 'paths' ? 'waypoints' : view.mode === 'rooms' ? 'hulls' : 'both'),
    rect
  )
}
function tool(name) {
  app.draft?.close()
  app.clearAnalysis?.()
  app.layout?.close()
  view.transform = null
  if (name !== 'wire') app.device = null
  else if (app.device && view.byId[app.device.id]?.pins.length) app.device.pane = 'pins'
  app.resetDrag?.()
  app.prefab = null
  app.toolName = name
  app.connecting = null
  view.hover = null
  hint()
  if (view.mode === 'clean') mode('design')
  if (name === 'Hull' || name === 'Gap') mode('rooms')
  else if (name === 'WayPoint') mode('paths')
  else if (name === 'wire') mode('wires')
  if (name === 'wire' || name === 'link') {
    app.right = 'inspect'
    if (!app.device && innerWidth > 960) expand('right')
  }
  if (['Hull', 'Gap', 'WayPoint'].includes(name)) view.selection.clear()
  refreshLeft()
  renderRight()
  chrome()
  draw()
}
function place(key) {
  app.draft?.close()
  app.clearAnalysis?.()
  app.layout?.close()
  app.device = null
  const p = app.catalog.prefabs[key]
  if (!p) throw Error('该部件已不在当前内容包中')
  app.resetDrag?.()
  app.toolName = 'place'
  app.prefab = key
  app.connecting = null
  app.right = 'inspect'
  view.selection.clear()
  if (['wires', 'paths', 'rooms', 'clean'].includes(view.mode)) mode('design')
  hint()
  refreshLeft()
  renderRight()
  chrome()
  draw()
}
function cancel() {
  if (!$('#popup').hidden) {
    $('#popup').hidden = true
    return
  }
  if (app.draft) return app.draft.close()
  if (view.analysis) return app.clearAnalysis(true)
  if (app.device) return closeDevice(app)
  if (app.connecting) return cancelWire()
  if (view.transform) {
    view.transform = null
    renderRight(true)
    draw()
    return
  }
  if (app.toolName !== 'select' || app.prefab) tool('select')
  else if (app.dismissNotes?.()) return
  else if (view.mode !== 'design') mode('design')
  else select([])
}
const panelLimit = () => innerWidth <= 740 ? 0 : innerWidth <= 960 ? 1 : 2
const hideInspector = () => localStorage.getItem('substudio.hideInspector') === '1'
let focusLayout, layoutLimit
function toggleFocus(reset = false) {
  const studio = $('#studio')
  const button = $('[data-action=panels]')
  const active = !focusLayout
  if (active) {
    focusLayout = {
      left: app.left, right: app.right,
      hideLeft: studio.classList.contains('no-left'),
      hideRight: studio.classList.contains('no-right'),
      cx: view.cx, cy: view.cy, zoom: view.zoom, autoFit: app.autoFit,
      selection: app.getIds(), device: app.device, anchor: $('#device').anchor,
    }
    app.autoFit = false
    app.device = null
    $('#device').hidden = true
    studio.classList.add('no-left', 'no-right')
    $('[data-action=inspect-panel]').setAttribute('aria-expanded', 'false')
  } else {
    const saved = focusLayout
    focusLayout = null
    layoutLimit = panelLimit()
    studio.classList.toggle('no-left', saved.hideLeft || !layoutLimit)
    studio.classList.toggle('no-right', saved.hideRight || !layoutLimit || (layoutLimit === 1 && !saved.hideLeft))
    if (!reset) {
      view.cx = saved.cx
      view.cy = saved.cy
      view.zoom = saved.zoom
      app.autoFit = saved.autoFit
      view.selection = new Set(saved.selection.filter(available))
      app.device = saved.device && view.selection.has(saved.device.id) ? saved.device : null
      $('#device').anchor = saved.anchor
      app.left = saved.left
      app.right = saved.right
    }
  }
  studio.classList.toggle('canvas-focus', active)
  button.setAttribute('aria-pressed', String(active))
  button.title = active ? '退出专注模式 (Tab)' : '画布专注模式 (Tab)'
  button.setAttribute('aria-label', active ? '退出专注模式' : '画布专注模式')
  button.innerHTML = active ? icon('minimize-2') + '退出专注' : icon('expand')
  $(active ? '#focus-controls' : '#zoom').append(button)
  if (reset) return
  if (!active) {
    renderLeft()
    renderRight(true)
  }
  board.focus({ preventScroll: true })
}
function expand(which) {
  const el = $('#studio')
  el.classList.remove('no-' + which)
  if (innerWidth <= 960) el.classList.add(`no-${which === 'right' ? 'left' : 'right'}`)
}
function available(id) {
  const e = view.byId[id]
  return e && !view.isLocked(e) && !view.layerHidden(e)
}
function select(ids, { focus = false, keepTab = false, device = null } = {}) {
  app.draft?.close()
  app.clearAnalysis?.()
  app.layout?.close()
  $('#popup').hidden = true
  const valid = ids.filter(available)
  if (focus && ids.length && !valid.length) {
    toast('对象所在图层已隐藏或锁定，请在图层面板中调整')
    return
  }
  app.device = device
  view.transform = null
  view.selection = new Set(valid)
  if (!keepTab) app.right = 'inspect'
  if (focus && valid.length) {
    const e = view.byId[valid[0]]
    if (e.wire) mode('wires')
    else if (e.kind === 'WayPoint') mode('paths')
    else if (['Hull', 'Gap'].includes(e.kind)) mode('rooms')
    else if (['clean', 'rooms', 'paths'].includes(view.mode)) mode('design')
    view.focus(valid)
    app.autoFit = false
  }
  if (!focusLayout && valid.length && !device && innerWidth > 960) expand('right')
  app.selectionCoverage?.()
  if (app.right === 'checks' || app.right === 'history') renderDevice(app)
  else renderRight()
  chrome()
  draw()
  $$('.obj-row[data-select]').forEach((b) =>
    b.classList.toggle('selected', view.selection.has(+b.dataset.select))
  )
}
function agentFocus(state) {
  if (!state.focus || state.focusSerial === appliedFocus) return
  appliedFocus = state.focusSerial
  const { ids, rect, mode: targetMode } = state.focus
  tool('select')
  if (state.focus.lighting != null) setLighting(state.focus.lighting)
  mode(targetMode === 'agent' && !agentWindow ? 'design' : targetMode in modes ? targetMode : 'design')
  if (state.focus.openDevices && ids.length && ids.every((n) => canOpenDevice(view.byId[n]))) {
    if (ids.length === 2) openDevicePair(app, view.byId[ids[0]], view.byId[ids[1]])
    else openDevice(app, view.byId[ids[0]])
  } else select(ids)
  if (rect) view.fit(rect, 0, 12)
  else if (ids.length) view.focus(ids)
  else view.fit(view.scene.bounds, 0.055)
  app.autoFit = false
}
async function refresh(force = false, opts = {}) {
  const current = app.scene
  const s = opts.scene ?? (await call('scene'))
  if (app.scene && s.session === app.scene.session && s.revision < app.scene.revision) return
  const reset =
    force ||
    !current ||
    s.session !== current.session ||
    s.document !== current.document ||
    s.scope !== current.scope ||
    s.scopeRevision !== current.scopeRevision
  const fresh = !app.catalog || app.catalog.revision !== s.catalogRevision || current?.session !== s.session
  const coverage = view.analysis?.mode === 'coverage' && !reset
  if (fresh) {
    app.catalog = await loadCatalog()
    loadGameUI(app.catalog)
    if (!app.catalog.prefabs[app.wireColor]) app.wireColor = ''
    art.clear()
    clearArt()
  }
  if (reset && focusLayout) toggleFocus(true)
  if (reset) {
    selectionKey = null
    pinButton.hidden = true
  }
  if (s.document !== current?.document && panelLimit() === 2)
    $('#studio').classList.toggle('no-right', hideInspector())
  app.scene = s
  $('#studio').classList.toggle('empty-workspace', !s.hasDocument)
  $('#start-screen').hidden = s.hasDocument
  motion?.opened(s.hasDocument)
  if (current && reset) motion?.transition(s.hasDocument)
  if (reset || fresh || current.revision !== s.revision) {
    $('#popup').hidden = true
    app.draft?.close()
    app.layout?.close()
    app.resetDrag?.()
  }
  if (reset || fresh) {
    app.recentCopy = null
    app.device = null
    app.toolName = 'select'
    app.prefab = null
    app.connecting = null
    hint()
    if (reset) {
      app.right = 'inspect'
      app.left = 'parts'
      view.mode =
        !s.counts.Item && !s.counts.Structure && s.counts.Hull ? 'rooms' : agentWindow ? 'agent' : 'design'
      appliedFocus = 0
      lastMode = 'design'
      if (s.document !== current?.document) setLighting(false)
    }
  }
  app.clearAnalysis?.()
  view.bind(s, app.catalog, reset)
  if (reset) {
    app.autoFit = true
    resize()
  }
  if (!s.hasDocument) {
    clearTimeout(viewTimer)
    app.lastView = null
    view.labels = []
    $('#device').hidden = true
    $('#device').replaceChildren()
    $('#left-content').replaceChildren()
    $('#right-content').replaceChildren()
    $('#tip').hidden = true
    chrome()
    return
  }
  if (opts.select) view.selection = new Set(opts.select)
  for (const id of view.selection) if (!available(id)) view.selection.delete(id)
  if (app.device) {
    const device = view.byId[app.device.id]
    if (
      view.selection.size !== 1 ||
      !view.selection.has(app.device.id) ||
      !(app.device.pane === 'inventory'
        ? usableInventory(device)
        : app.device.pane === 'control' || app.device.pane === 'circuit'
          ? canOpenDevice(device)
          : device.pins?.length)
    )
      app.device = null
  }
  const source = app.connecting
  if (source && !routeValid(app)) {
    app.connecting = null
    hint()
  }
  if (reset || fresh) renderLeft()
  else refreshLeft()
  if (coverage) app.selectionCoverage?.()
  renderRight(!reset && !opts.select)
  chrome()
  agentFocus(s)
  draw()
}
let pendingEdit
async function mutate(change) {
  const previous = pendingEdit
  app.busy = true
  const task = (async () => {
    if (previous && !same(await previous, app.scene)) throw Error('蓝图已更新，请重新选择对象')
    try {
      return await change()
    } catch (err) {
      if (err.status === 409) await refresh()
      throw err
    }
  })()
  pendingEdit = task
  try {
    return await task
  } finally {
    if (pendingEdit === task) {
      pendingEdit = null
      app.busy = false
    }
  }
}
function markIssue(index, unimportant) {
  return mutate(async () => {
    const result = await call('mark_issue', { ...guard(app.scene), index, unimportant })
    await refresh()
    return result
  })
}
function edit(operations, label, options = {}) {
  return mutate(async () => {
    const base = options.expected || app.scene
    const result = await changeScene(base, typeof operations === 'function' ? operations() : operations, {
      label,
      dryRun: false,
    })
    const { result: changes, ...scene } = result
    const ids = options.selectPasted
      ? changes.pasted
      : options.selectCreated && changes.created.length
        ? [changes.created[0]]
        : options.select
    if (options.selectPasted) {
      app.device = null
      app.connecting = null
      app.prefab = null
      app.toolName = 'select'
      hint()
      if (view.mode === 'clean') mode('design')
    }
    await refresh(false, { select: ids, scene: same(base, app.scene) ? scene : null })
    if (options.selectPasted && same(result, app.scene) && ids.every((id) => view.selection.has(id))) {
      app.recentCopy = { selection: view.selection, until: performance.now() + 5000 }
      view.hover = null
    }
    if (changes.overrideChanges?.length)
      toast(changes.overrideChanges.length + ' 台设备已改用蓝图参数')
    else if (changes.newIssues.length) toast(changes.newIssues[0].text, false, 'triangle-alert')
    return result
  })
}
function chooseWire(key) {
  if (app.connecting?.rewire || app.busy) return
  if (key && !wireChoices(app.catalog).some((p) => p.key === key)) throw Error('这件物品不能用作线缆')
  if (!app.device && view.mode === 'wires' && app.toolName !== 'wire') tool('wire')
  app.wireColor = key
  if (app.connecting) app.connecting.wire = key || defaultWire(app.connecting.power)
  const select = $('#wire-type')
  if (select) select.value = key
  updateWirePalette(app)
  for (const unit of $$('#device [data-device-id]')) if (unit.layout) paintPanel(app, unit.layout)
  draw()
}
function startWire(draft) {
  app.connecting = draft
  app.toolName = 'wire'
  mode('wires')
  const source = view.byId[draft.id]
  const label = source.pins?.find((p) => p.name === draft.pin)?.label || draft.pin
  hint(draft.rewire ? '改接电线 #' + draft.wireId : source.name + ' #' + source.id + ' · ' + label + '  →  …')
  renderRight(true)
  board.focus({ preventScroll: true })
  draw()
}
function liftWire(id, name, wireId) {
  if (app.busy || app.connecting) return
  startWire(liftEnd(app, id, name, wireId))
}
function cancelWire() {
  app.connecting = null
  hint()
  renderRight(true)
  chrome()
  draw()
}
async function pin(id, pinName) {
  if (app.busy) return
  const e = view.byId[id],
    p = e.pins.find((v) => v.name === pinName)
  const start = app.connecting
  const reason = pinStatus(app, e, p)
  if (reason) throw Error(reason)
  if (!start) {
    startWire({ id, pin: pinName, power: p.power, nodes: [], wire: app.wireColor || defaultWire(p.power) })
    return
  }
  if (atPin(start.rewire || start, e, p)) return cancelWire()
  const floating = !!app.device
  const ops = connectionOps(view, start, e, p)
  const label = start.rewire ? '改接电线 #' + start.wireId : '连接 #' + start.id + ' 与 #' + id
  await edit(ops, label, floating ? {} : start.rewire ? { select: [start.wireId] } : { selectCreated: true })
  if (floating) cancelWire()
  else tool('select')
}
async function switchScope(scope) {
  await call('scope', { ...guard(app.scene), scope })
  await refresh(true)
}
async function importFile(file, point) {
  if (!file) return
  if ($('#campaign-submit')?.disabled) return
  releaseCampaign()
  if (/\.save$/i.test(file.name)) return inspectCampaign(app, file, dlg.openDoc)
  if (app.scene.hasDocument && /\.(png|jpe?g|bmp|webp)$/i.test(file.name))
    return imageDialog(app, { file, point })
  const assembly = /\.xml$/i.test(file.name)
  if (!assembly && !/\.sub$/i.test(file.name)) throw Error('请选择 .sub 蓝图、.save 存档或 .xml 组合')
  if (assembly && file.size > 64 * 1024 * 1024) throw Error('组合文件超过 64 MiB')
  const data = await fileData(file)
  if (assembly) return dlg.modules(point, 'file', { data, filename: file.name })
  await dlg.openDoc('import', { data })
}

async function copySelection(ids) {
  const request = mutate(async () => {
    const reply = await call('copy', { ...guard(app.scene), ids })
    const clip = reply.clipboard
    app.scene.clipboard = clip
    const description = ['已复制 ' + clip.count + ' 个对象']
    if (clip.wires) description.push(clip.wires + ' 根电线')
    if (clip.externalWires) description.push('已排除 ' + clip.externalWires + ' 根外接线')
    toast(description.join(' · '))
    return reply
  })
  app.copying = request
  try {
    return await request
  } finally {
    if (app.copying === request) app.copying = null
  }
}
function paste(point) {
  const op = point ? { op: 'paste', x: point[0], y: point[1] } : { op: 'paste' }
  return edit([op], point ? '粘贴对象' : '原位粘贴', { selectPasted: true })
}
async function action(a, el) {
  const ids = app.getIds(),
    e = view.byId[ids[0]]
  if (a === 'close') {
    close()
    return
  }
  if (a === 'device-open' && e) return openDevice(app, e)
  if (a === 'device-circuit' && e?.circuit) return openDevice(app, e, 'circuit')
  if (a === 'arrange-circuit') return editCircuit(app)
  if (
    a.startsWith('analysis-') ||
    ['coverage', 'coverage-all', 'trace-active', 'trace', 'isolate-active', 'wire-only'].includes(a)
  )
    return app.analysisAction(a)
  if (a === 'generate') return app.generate()
  if (a === 'device-pair' && ids.length === 2) return openDevicePair(app, e, view.byId[ids[1]])
  if (a === 'device-close') return closeDevice(app)
  if (a === 'new') return dlg.create()
  if (a === 'library') return dlg.library()
  if (a === 'import') return importDialog()
  if (a === 'game-assemblies') return dlg.modules(null, 'game')
  if (a === 'texture' || a === 'skin') return imageDialog(app, { target: a === 'skin' ? e : null })
  if (a === 'restore-skin') return edit([{ op: 'skin', id: e.id, key: null }], '恢复原始贴图')
  if (a === 'properties') return dlg.properties()
  if (a === 'help') return dlg.help()
  if (a === 'close-document') return closeDocument()
  if (a === 'delete') return dlg.remove()
  if (a === 'batch') return dlg.batch()
  if (a === 'xml') return dlg.xml()
  if (a === 'route') return dlg.route()
  if (a === 'packages') return dlg.packages()
  if (a === 'save' || a === 'save-as') {
    await finishEditing()
    const showOptions = !!el && ['Player', 'Shuttle', 'OutpostModule'].includes(app.scene.mainKind)
    return dlg.save('save', { saveAs: a === 'save-as' || showOptions })
  }
  if (a === 'linked-save' || a === 'linked-export' || a === 'linked-replace') {
    await finishEditing()
    if (app.scene.scope < 0) throw Error('请先选择关联艇')
    if (a === 'linked-replace') return dlg.library(true)
    return dlg.save(a === 'linked-save' ? 'save' : 'export', { linked: true })
  }
  if (a === 'download' || a === 'publish' || a === 'pack') {
    await finishEditing()
    return dlg.save(a === 'download' ? 'export' : a)
  }
  if (a === 'png') return dlg.screenshot()
  if (a === 'export')
    return popup(el, [
      ...(app.scene.scope < 0 ? [] : [
        '关联艇 · ' + app.scene.meta.name,
        ['linked-export', 'file-down', '单独导出关联艇'],
        ['linked-save', 'file-plus-2', '另存为项目'],
        ['linked-replace', 'refresh-cw', '替换关联艇'],
        '整艇 · ' + app.scene.mainName,
      ]),
      ['save-as', 'file-plus-2', '另存为项目', 'Ctrl+Shift+S'],
      ...(!app.scene.customTextures ? [['download', 'file-down', '导出 .sub 文件']] : []),
      ['pack', 'boxes', '导出 Mod 压缩包'],
      ['publish', 'package', '导出至本地 Mod'],
      null,
      ['png', 'image-down', '导出 PNG 图像'],
      null,
      ['close-document', 'x', '关闭蓝图', 'Ctrl+W'],
    ])
  if (a === 'clean' || a === 'rooms') {
    return mode(view.mode === a ? (lastMode === a ? 'design' : lastMode) : a)
  }
  if (a === 'modes')
    return popup(
      el,
      Object.entries(modes)
        .filter(([k]) => k !== 'agent' || agentWindow)
        .map(([k, title]) => ['mode-' + k, modeIcons[k], title, modeKeys[k], k === view.mode])
        .concat([['coverage-all', 'radar', '全艇射界', '', view.analysis?.mode === 'coverage']])
    )
  if (a.startsWith('mode-')) {
    tool('select')
    mode(a.slice(5))
    renderRight()
    return
  }
  if (a === 'step')
    return popup(
      el,
      [1, 4, 8, 16, 32, 64].map((n) => [
        'step-' + n,
        'grid-2x2',
        n + ' px',
        n === (view.mode === 'wires' ? 8 : 16) ? '游戏网格' : '',
        n === view.activeStep,
      ])
    )
  if (a.startsWith('step-')) {
    if (view.mode === 'wires') view.wireStep = +a.slice(5)
    else view.step = +a.slice(5)
    view.dirty = true
    app.snap = true
    await app.updateSnapSettings({ grid: true })
  }
  if (a === 'undo' || a === 'redo') {
    return mutate(async () => {
      if (!(a === 'undo' ? app.scene.canUndo : app.scene.canRedo)) return app.scene
      const result = await call(a, guard(app.scene))
      app.recentCopy = null
      await refresh()
      return result
    })
  }
  if (a === 'select' || a === 'link') return tool(a)
  const rotationMode = a === 'rotation-absolute' || a === 'rotation-relative'
  if (rotationMode || a === 'transform-rotation' || a === 'transform-scale') {
    const pivot = pivotOf(view, ids)
    if (!pivot || app.busy) return
    if (a !== 'transform-scale' && ids.length === 1 && view.prefabs[e.key]?.allowRotation === false)
      return toast('此部件不支持旋转')
    if (app.toolName !== 'select' || app.device) tool('select')
    if (view.mode === 'clean') mode('design')
    app.resetDrag()
    const key = a.slice('transform-'.length)
    const opts = rotationMode
      ? { ...view.transform, rotation: true, relative: a === 'rotation-relative' }
      : { ...view.transform, [key]: !view.transform?.[key] }
    view.transform = opts.rotation || opts.scale ? opts : null
    const [x, y] = view.screen(...pivot)
    if (view.transform && (x < 32 || y < 32 || x > view.w - 32 || y > view.h - 72)) {
      view.focus(ids)
      app.autoFit = false
    }
    renderRight(true)
    draw()
    return
  }
  if (a === 'lighting') {
    setLighting(!view.lighting)
    if (view.selection.size === 1 && app.right === 'inspect') renderRight()
  }
  if (a === 'crossing') app.crossing = !app.crossing
  if (a === 'snap') app.snap = !app.snap
  if (a === 'grid') {
    view.grid = !view.grid
    view.dirty = true
  }
  if (a === 'left' || a === 'right') {
    const panels = $('#studio').classList
    if (panels.contains('no-' + a)) expand(a)
    else panels.add('no-' + a)
    if (a === 'right' && panelLimit() === 2 && !focusLayout)
      localStorage.setItem('substudio.hideInspector', panels.contains('no-right') ? '1' : '0')
  }
  if (a === 'panels') toggleFocus()
  if (a === 'inspect-panel') {
    const open = $('#studio').classList.contains('no-right')
    if (open) {
      app.right = 'inspect'
      expand('right')
      renderRight(true)
    } else $('#studio').classList.add('no-right')
    el.setAttribute('aria-expanded', String(open))
    board.focus({ preventScroll: true })
  }
  if (a === 'reset-layers') {
    view.hidden.clear()
    view.locked.clear()
    view.shown.clear()
    mode('design')
    renderLeft()
  }
  if (a === 'fit' || a === 'focus') {
    if (a === 'focus' && e) {
      view.focus(ids)
      app.autoFit = false
    } else {
      view.fit(app.layout?.bounds || view.analysis?.bounds || view.scene.bounds, 0.055, 2)
      app.autoFit = true
    }
  }
  if (['in', 'out', 'actual'].includes(a)) {
    view.scale(a === 'actual' ? 1 / view.zoom : a === 'in' ? 1.25 : 0.8)
    navigate()
  }
  if (a === 'search') return searchParts()
  if (a === 'object-search') return objectSearch()
  if (a === 'select-results') return select(app.results || [])
  if (a === 'all') return select(view.order.filter((e) => view.selectable(e)).map((e) => e.id))
  if (a === 'copy-selection' && e) return copySelection(ids)
  if (a === 'save-module' && e) return dlg.saveModule(ids)
  if (a === 'modules') return dlg.modules()
  if (a === 'paste-in-place') return paste()
  if (a === 'copy-info' && e) return copyText(JSON.stringify(await call('inspect', { ids }), null, 2))
  if (a === 'duplicate' && e)
    return edit([{ op: 'duplicate', ids, dx: view.step, dy: -view.step }], '创建副本', { selectPasted: true })
  if (a.startsWith('align-')) return app.arrange(a.slice(6))
  if (e && (a === 'rotateL' || a === 'rotateR')) {
    const rotation = a === 'rotateL' ? -15 : 15
    return edit([{ op: 'transform', ids, rotation }], '旋转对象')
  }
  if (e && (a === 'flipX' || a === 'flipY')) {
    const key = a === 'flipX' ? 'FlippedX' : 'FlippedY'
    const field = key.toLowerCase()
    const flipped = flag(e.attrs[field] ?? e.attrs[key])
    return edit([{ op: 'set', id: e.id, attrs: { [field]: !flipped } }], '翻转对象')
  }
  chrome()
  draw()
}
async function finishEditing() {
  document.activeElement?.blur()
  if (pendingEdit) await pendingEdit
  if (app.saving) await app.saving
}
let deciding = false
async function closeDocument(host, restart = false) {
  if (deciding) return
  deciding = true
  async function finish(discard = false) {
    if (app.scene.hasDocument) await call('close', { ...guard(app.scene), discard })
    if (host) host.postMessage(restart ? 'update-approved' : 'close-approved')
    else await refresh()
  }
  try {
    await finishEditing()
    if (host) {
      const { held } = await navigator.locks.query()
      if (held.filter((l) => l.name === 'substudio-window').length > 1) {
        if (restart) throw Error('请先关闭其他 SubStudio 窗口。')
        host.postMessage('close-window')
        return
      }
    }
    const state = await call('status')
    if (!same(state, app.scene)) await refresh()
    if (!app.scene.dirty) return await finish()
    $('#popup').hidden = true
    const version = guard(app.scene)
    const choice = await dlg.askClose(app.scene.mainName)
    if (choice === 'cancel') return
    if (!same(version, app.scene)) throw Error('蓝图已变更，请重新确认')
    if (choice === 'save') return await dlg.save('save', { afterSave: () => finish() })
    if (choice === 'discard') await finish(true)
  } catch (error) {
    if (error.status === 409) await refresh()
    if (error instanceof TypeError && app.offline && host && !restart) host.postMessage('close-offline')
    else throw error
  } finally {
    deciding = false
  }
}
function desktopClose() {
  const host = window.chrome?.webview
  if (!host) return
  if (!agentWindow) installUpdates(host)
  navigator.locks.request(
    'substudio-window',
    { mode: 'shared' },
    () => new Promise((release) => window.addEventListener('pagehide', release, { once: true }))
  )
  host.addEventListener('message', (ev) => {
    if (ev.data === 'request-close') run(() => closeDocument(host))
    if (ev.data === 'request-update') run(() => closeDocument(host, true))
    if (ev.data === 'download-cancelled') toast('已取消导出', false, 'x')
    if (ev.data === 'download-failed') toast('导出失败，请检查保存位置并重试。', true)
    if (ev.data?.downloadPath) toast('文件已保存 · ' + ev.data.downloadPath)
    if (!$('#modal[open] #choose-folder')) return
    if (ev.data === 'campaign-not-unique') notifyError(Error('请选中一份存档'))
    if (ev.data === 'campaign-folder-error') notifyError(Error('无法读取存档文件夹，请直接选择 .save 文件'))
    if (ev.data === 'campaign-file')
      run(async () => {
        const file = await ev.additionalObjects[0].getFile().catch(() => {
          throw Error('无法读取这份存档，请检查文件是否已移走或被占用')
        })
        if ($('#modal[open] #choose-folder')) await importFile(file)
      })
  })
  host.postMessage('editor-ready')
}
function events() {
  document.addEventListener('contextmenu', (event) => event.preventDefault())
  document.addEventListener('pointerover', (event) => {
    if (app.connecting && event.target.closest('[data-pin]')) draw()
  })
  for (const i of $$('i[data-icon]')) i.outerHTML = icon(i.dataset.icon)
  $('#tools').innerHTML = Object.entries(tools)
    .map(
      ([k, [ic, title, key]]) =>
        `${['Hull', 'wire', 'ruler'].includes(k) ? '<b></b>' : ''}<button data-tool="${k}" title="${title}${key ? ' (' + key + ')' : ''}" aria-label="${title}">${icon(ic)}</button>`
    )
    .join('')
  const selectTool = $('[data-tool=select]')
  selectTool.title += ' · Ctrl 拖动框选 · Alt 单击轮选'
  selectTool.insertAdjacentHTML(
    'afterend',
    `<button data-action="crossing" aria-label="交叉框选" aria-pressed="false" title="交叉框选 · 选框碰到即可选中，按住 Alt 临时开启">${icon('scan')}</button>`
  )
  if (app.generate)
    $('[data-tool=WayPoint]').insertAdjacentHTML(
      'afterend',
      `<button data-action="generate" title="生成" aria-label="生成" aria-pressed="false">${icon('generate')}<span>生成</span></button>`
    )
  for (const input of [$('#input'), $('#save-folder')]) {
    input.onchange = () =>
      run(() => {
        try {
          return importFile(pickFile(input.files, input.id === 'save-folder'))
        } finally {
          input.value = ''
        }
      })
  }
  document.addEventListener('pointerdown', (ev) => {
    const popup = $('#popup')
    if (!popup.contains(ev.target) && !popup.owner?.contains(ev.target)) popup.hidden = true
    if (!ev.target.closest('[data-prefab]')) tipEvent()
  })
  document.addEventListener('click', (ev) =>
    run(async () => {
      const b = ev.target.closest('button')
      if (!b || b.disabled) return
      const d = b.dataset
      if (d.start) return action(d.start, b)
      if (d.action) {
        if (d.action === 'refresh-library') return
        await action(d.action, b)
      } else if (d.menu) {
        const menu = $('#popup')
        menu.hidden = true
        if (menu.command) return menu.command(d.menu)
        await action(d.menu, b)
      } else if (d.tool) tool(d.tool)
      else if (d.select) {
        if (app.prefab) tool('select')
        const id = +d.select
        if (ev.shiftKey) {
          const ids = new Set(view.selection)
          if (ids.has(id)) ids.delete(id)
          else ids.add(id)
          select([...ids])
        } else select([id], { focus: true })
      } else if (d.left) {
        app.left = d.left
        renderLeft()
      } else if (d.right) {
        app.right = d.right
        renderRight()
      }
    })
  )
  $('#modal').addEventListener('input', () => $('.dialog-error')?.remove())
  $('#modal').addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && !ev.isComposing && ev.target.matches('input[type="search"]')) {
      ev.preventDefault()
      close()
      return
    }
    if (
      ev.key === 'Enter' &&
      !ev.isComposing &&
      ev.target.matches('input:not([type=checkbox])') &&
      $('#confirm')
    ) {
      ev.preventDefault()
      $('#confirm').click()
    }
  })
  $('#modal').addEventListener('close', () => {
    if ($('#modal').open) return
    releaseCampaign()
    $('#modal').replaceChildren()
    board.focus()
  })
  window.addEventListener('pagehide', releaseCampaign)
  if (!window.chrome?.webview)
    window.addEventListener('beforeunload', (ev) => {
      if (app.scene?.dirty) {
        ev.preventDefault()
        ev.returnValue = ''
      }
    })
  initializePanels(app)
  gestures(app)
  installAnalysis(app)
  installArrangement(app)
  document.addEventListener('visibilitychange', draw)
  reduceMotion.addEventListener('change', draw)
  dlg.initDialogs(app)
  new ResizeObserver(resize).observe(board)
  function compact() {
    const limit = panelLimit()
    if (layoutLimit === limit) return
    layoutLimit = limit
    const studio = $('#studio')
    if (focusLayout) {
      if (limit < 2 && !studio.classList.contains('no-right')) studio.classList.add('no-left')
      return
    }
    studio.classList.toggle('no-right', limit < 2 || hideInspector())
    studio.classList.toggle('no-left', !limit)
  }
  compact()
  for (const limit of [740, 960])
    matchMedia('(max-width:' + limit + 'px)').addEventListener('change', compact)
}
async function sync() {
  if (!app.busy && app.scene) {
    try {
      const lastClipboard = app.scene.clipboard
      const sequence = viewSequence
      const state = await call('status', windowId ? { window: windowId, sequence } : {})
      if (windowId && sequence === viewSequence && same(state, app.scene)) {
        showPin(state)
        if (state.reportView && state.hasDocument) await sendView()
      }
      if (windowId) {
        syncReview(state)
        await app.syncNotes(state)
      }
      await app.syncPreferences(state)
      if (same(state, app.scene) && app.scene.clipboard === lastClipboard) app.scene.clipboard = state.clipboard
      if (!same(state, app.scene) || state.catalogRevision !== app.scene.catalogRevision) {
        if (!document.querySelector('dialog[open]')) {
          await refresh()
          if (state.hasDocument) toast('蓝图已更新')
        }
      } else if (state.focusSerial !== appliedFocus) agentFocus(state)
      if (app.offline) {
        app.offline = false
        toast('本地服务已连接')
      }
    } catch {
      if (!app.offline) {
        toast('与本地编辑服务的连接中断', true)
        app.offline = true
      }
    }
  }
  setTimeout(sync, document.hidden ? 2400 : 800)
}
function expose() {
  window.SubStudio = Object.freeze({
    state: () => {
      const r = board.getBoundingClientRect()
      return {
        ...guard(app.scene),
        ...viewState(),
        wireGrid: app.scene.wireGrid,
        wireStep: view.mode === 'wires' ? view.activeStep : undefined,
        clipboard: app.scene.clipboard ? { ...app.scene.clipboard } : null,
        viewport: { x: r.x, y: r.y, w: r.width, h: r.height, devicePixelRatio },
        turretArc: arcInfo(view.turretArc, r.x, r.y),
        ...(view.marquee ? { marquee: { ids: [...view.marquee.ids], crossing: view.marquee.crossing } } : {}),
        ...(view.transformed ? { transformOverlaps: view.transformed.overlaps } : {}),
        controls: view.controlHandles.map(({ key, title, pt }) => ({
          key,
          title,
          point: [pt[0] + r.x, pt[1] + r.y],
        })),
        labels: view.labels.map((l) => ({
          ...l,
          screenPoint: [l.point[0] + r.x, l.point[1] + r.y],
          click: [r.x + l.x + l.w / 2, r.y + l.y + l.h / 2],
        })),
        ...(view.analysis
          ? { analysis: { mode: view.analysis.mode, ids: view.analysis.ids, report: view.analysis.report } }
          : {}),
        document: app.scene.document,
        scope: app.scene.scope,
        hasDocument: app.scene.hasDocument,
        name: app.scene.meta.name ?? null,
        dirty: app.scene.dirty,
      }
    },
    screenToWorld: (x, y) => {
      const r = board.getBoundingClientRect()
      return view.world(x - r.x, y - r.y)
    },
    worldToScreen: (x, y) => {
      const r = board.getBoundingClientRect(),
        p = view.screen(x, y)
      return [p[0] + r.x, p[1] + r.y]
    },
    pick: (x, y) => {
      const r = board.getBoundingClientRect()
      return view.pick(x - r.x, y - r.y).map((e) => ({ id: e.id, identifier: e.identifier, name: e.name }))
    },
    call: async (action, params = {}) => {
      const result = await call(action, params)
      if (result.session && (!same(result, app.scene) || action === 'texture')) await refresh()
      if (action === 'copy' && same(result, app.scene)) app.scene.clipboard = result.clipboard
      if (action === 'focus') agentFocus(result)
      return result
    },
    survey: async (opts = {}) => {
      const scene = app.scene
      const report = await call('survey', { ...guard(scene), ...opts })
      if (opts.image !== false && (report.items?.length || report.rooms?.length)) {
        const { png, ...picture } = await call('snapshot', { ...guard(scene), mode: 'survey', report })
        if (!same(scene, app.scene)) throw Error('绘制期间文档已更改，请重新查询')
        return { ...report, picture, png }
      }
      return report
    },
    generate: async ({ session, revision, dryRun = true, image = dryRun, mode, ...options } = {}) => {
      const scene = app.scene
      const stamp =
        dryRun === true && session == null && revision == null ? guard(scene) : { session, revision }
      if (!same(stamp, scene)) throw Error('请先读取当前蓝图的会话和版本')
      const operations = [{ ...options, op: 'generate' }]
      const picture = image
        ? await window.SubStudio.snapshot({
            ...stamp,
            mode: mode || (options.target === 'waypoints' ? 'paths' : 'rooms'),
            operations,
          })
        : null
      if (picture && dryRun === true) return { ...stamp, scope: scene.scope, ...picture }
      const result = await window.SubStudio.call('edit', { ...stamp, operations, dryRun, label: '生成' })
      return picture ? { ...picture, ...result } : result
    },
    settings: async (changes) => {
      if (changes !== undefined) await app.updatePreferences(changes)
      return app.preferences
    },
    analyze: async (opts = {}) => {
      if (!['coverage', 'trace', 'wire'].includes(opts.mode)) throw Error('请选择射界、来源或单线分析')
      const scene = app.scene
      const result = await window.SubStudio.snapshot(opts)
      if (!same(scene, app.scene)) throw Error('分析期间蓝图已更改，请重新读取')
      return { ...guard(scene), scope: scene.scope, ...result }
    },
    snapshot: async (opts = {}) => {
      if ((opts.session != null || opts.revision != null) && !same(opts, app.scene))
        throw Error('蓝图已变化，请重新读取当前视图')
      if (opts.key && opts.operations) throw Error('请打开蓝图后再预演修改')
      return call('snapshot', { ...opts, ...guard(app.scene) })
    },
    ready: async () => {
      await view.finish()
      return { labels: view.labels, missing: [...art.failed] }
    },
  })
}
async function start() {
  try {
    await waitForStudio()
    await initPreferences(app)
    events()
    $('#loading-message').textContent = '正在载入编辑器…'
    await refresh(true)
    await view.finish()
    expose()
    desktopClose()
    if (motion) motion.ready()
    else $('#loading').hidden = true
    sync()
  } catch (err) {
    console.error(err)
    window.chrome?.webview?.postMessage('editor-start-failed')
    motion?.failed()
    $('#loading-message').innerHTML = esc(err.message) + '<br><button class="outline">重新连接</button>'
    $('#loading-message button').onclick = () => location.reload()
  }
}
start()
