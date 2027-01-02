import { helpFor, installPropertyHints } from './property-hints.js'
import { analysisPane, selectionTools } from './design-inspect.js'
import { arrangementTools } from './arrange.js'
import { routeValid } from './wiring.js'
import { connections, renderDevice, initDevice, terminal, canOpenDevice, instrumentKind } from './devices.js'
import { field, coordinate, controlEvents, rotationFields } from './controls.js'
import { propertyName, componentName } from './zh.js'
import { inventorySlots, dragInventory } from './inventory.js'
import {
  $,
  $$,
  esc,
  icon,
  groupedIssues,
  types,
  classes,
  kinds,
  icons,
  category,
  origin,
  pickOptions,
  searchBox,
  section,
  empty,
  num,
  entityType,
  idRow,
  actionBtn,
  tipEvent,
} from './ui.js'
import { call, guard } from './client.js'
import { changeDetails } from './change-details.js'
import { Art, color, lightSettings, rotationOf, storedRect, variableAppearance } from './art.js'
import { angleDelta, arcOperation, limitsAt } from './turret.js'
import { degrees, previewSelection } from './transform.js'
import { clamp } from './math.js'

const common =
  'reactor1 engine navterminal pump junctionbox battery supercapacitor lamp emergencylight door dockinghatch ladder fabricator deconstructor steelcabinet coilgun coilgunloader periscope divingsuitlocker suppliescabinet mediumwindowedsteelcabinet smallpump relaycomponent lightcomponent sonartransducer waterdetector motiondetector button switch lever shella0deg oxygenerator'.split(
    ' '
  )
const protectedNames =
  /^(id|identifier|rect|linked|linkedto\d*|originallinkedto|originalmyport|gap|ladders|contained|disconnectedwires|nodes|filepath|previewimage|checkval)$/i
const find = (words, ...parts) => words.every((w) => parts.join(' ').toLowerCase().includes(w))
const words = (s) => s.toLowerCase().trim().split(/\s+/)
const button = actionBtn
let app, view, art, iconsQueued, mini
let pendingFields = 0
const filters = {
  query: '',
  category: '',
  package: '',
  favorites: false,
  hidden: false,
  objectQ: '',
  kind: '',
  room: '',
  size: 72,
  objects: 100,
}
const favs = new Set(JSON.parse(localStorage.getItem('substudio.favorites') || '[]'))
const getPref = (k) => app.catalog.prefabs[k]
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)')
function reveal(node, from, duration) {
  if (!reducedMotion.matches && !document.documentElement.dataset.agent)
    node.animate([from, { opacity: 1, clipPath: 'inset(0)' }], { duration, easing: 'cubic-bezier(.16,1,.3,1)' })
}
function activeTab(side, tab) {
  for (const b of $$(`[data-${side}]`)) {
    const active = b.dataset[side] === tab
    b.classList.toggle('active', active)
    b.setAttribute('aria-pressed', String(active))
  }
  const panel = $('#' + side + '-content')
  if (panel.dataset.tab !== tab) {
    panel.dataset.tab = tab
    reveal(panel, { opacity: 0.48 }, 220)
  }
}
const selected = () => [...view.selection].map((i) => view.byId[i]).filter(Boolean)
export function initializePanels(editor) {
  app = editor
  app.requestIcons = requestIcons
  view = app.view
  art = new Art(requestIcons)
  const left = $('#left-content'),
    right = $('#right-content')
  const resize = new ResizeObserver((entries) => {
    requestIcons()
    if (entries.some((item) => item.target === right && item.contentRect.width > 0)) minimap()
  })
  resize.observe(left)
  resize.observe(right)
  left.addEventListener('input', (ev) => {
    const input = ev.target,
      id = input.id
    if (id === 'part-search' || id === 'obj-search') {
      filters[id === 'part-search' ? 'query' : 'objectQ'] = input.value
      if (id === 'part-search') updateParts()
      else updateObjects()
    }
  })
  left.addEventListener('keydown', (ev) => {
    if (ev.target.id !== 'obj-search' || ev.key !== 'Enter' || ev.isComposing || app.results.length !== 1)
      return
    ev.preventDefault()
    left.querySelector('[data-select]')?.click()
    view.canvas.focus({ preventScroll: true })
  })
  left.addEventListener('change', (ev) => {
    const key = ev.target.dataset.filter
    if (!key) return
    filters[key] = ev.target.value
    if (app.left === 'parts') updateParts()
    else updateObjects()
  })
  left.addEventListener('pointerover', (ev) => {
    const node = ev.target.closest('[data-prefab]')
    if (!node || node.contains(ev.relatedTarget)) return
    const p = getPref(node.dataset.prefab)
    tipEvent(
      node,
      `<strong>${esc(p.name)}</strong>${esc(p.sourceName || '')}<code>${esc(p.identifier)}</code>${p.description ? '<p>' + esc(p.description.slice(0, 120)) + '</p>' : ''}${p.width} × ${p.height} px · ${esc(category[p.category] || p.category)}${variableAppearance(p) ? ' · 随机装饰' : ''}<small>${esc(p.custom ? '自定义贴图' : p.package)}</small>`
    )
  })
  left.addEventListener('pointerout', (ev) => {
    const node = ev.target.closest('[data-prefab]')
    if (node && !node.contains(ev.relatedTarget)) tipEvent()
  })
  installPropertyHints()
  controlEvents(right)
  right.addEventListener('input', ({ target }) => {
    if (target.dataset.rotation) app.run(() => rotateInput(target, false))
    if (target.matches('[data-light-level]')) previewLevel(target)
  })
  right.addEventListener('keydown', (ev) => {
    if (!ev.target.dataset.rotation || !['Escape', 'Enter'].includes(ev.key)) return
    ev.preventDefault()
    ev.stopPropagation()
    if (ev.key === 'Escape') {
      app.resetDrag()
      ev.target.blur()
    } else if (!ev.repeat) app.run(() => rotateInput(ev.target, true))
  })
  right.addEventListener('focusout', ({ target }) => {
    if (view.transformDrag?.input === target) app.resetDrag()
  })
  right.addEventListener('change', (ev) => {
    if (!ev.target.matches('[data-light-level]')) return
    const input = previewLevel(ev.target)
    view.preview = null
    if (input.value !== input.defaultValue) input.dispatchEvent(new Event('change', { bubbles: true }))
  })
  dragInventory(app)
  initDevice(app)
  left.addEventListener('click', (ev) =>
    app.run(async () => {
      const b = ev.target.closest('button')
      if (!b) return
      const { prefab, filterBtn, lock, eye } = b.dataset
      if (prefab) {
        if (ev.target.closest('.fav')) {
          if (favs.has(prefab)) favs.delete(prefab)
          else favs.add(prefab)
          localStorage.setItem('substudio.favorites', JSON.stringify([...favs]))
          tipEvent()
          updateParts(true)
        } else {
          app.place(prefab)
          tipEvent()
        }
      }
      if (filterBtn) {
        filters[filterBtn] = !filters[filterBtn]
        b.classList.toggle('starred', filters[filterBtn])
        b.setAttribute('aria-pressed', String(filters[filterBtn]))
        updateParts()
      }
      if (lock || eye) {
        const list = lock ? view.locked : view.hidden,
          key = lock || eye
        if (lock) {
          if (list.has(key)) list.delete(key)
          else list.add(key)
        } else if (view.layerVisible(key)) {
          view.hidden.add(key)
          view.shown.delete(key)
        } else {
          view.hidden.delete(key)
          view.shown.add(key)
        }
        view.dirty = true
        view.hover = null
        const blocked = (id) => view.isLocked(view.byId[id]) || view.layerHidden(view.byId[id])
        if (app.connecting && !routeValid(app)) app.cancelWire()
        if (app.getIds().some(blocked)) app.select(app.getIds(), { keepTab: true })
        updateWireLocks()
        app.draw()
        layers()
      }
    })
  )
  right.addEventListener('change', (ev) => {
    if (ev.target.id === 'history-source') return filterHistory(ev.target.value)
    if (!ev.target.dataset.rotation) app.run(() => propertyChange(ev.target))
    else if (!ev.isTrusted) app.run(() => rotateInput(ev.target, true))
  })
  right.addEventListener('click', (ev) =>
    app.run(async () => {
      const summary = ev.target.closest('summary')
      if (summary && !summary.parentElement.open)
        reveal(summary.nextElementSibling, { clipPath: 'inset(0 0 18%)', opacity: 0.48 }, 220)
      const el = ev.target.closest('button')
      if (!el) return
      const d = el.dataset
      if (d.locateChange) return app.select([+d.locateChange], { focus: true, keepTab: true })
      if (d.arcSpan !== undefined) {
        const e = selected()[0]
        const [lo, hi] = e.turret.limits
        if (Math.abs(hi - lo - Number(d.arcSpan)) < 1e-6) return
        return app.edit([arcOperation(e.id, limitsAt((lo + hi) / 2, Number(d.arcSpan)))], '调整炮塔射界')
      }
      if (d.pin !== undefined) await app.pin(+d.entity, d.pin)
      if (d.disconnect)
        await app.edit([{ op: 'remove', ids: [+d.disconnect] }], '断开电线', { select: [+d.entity] })
      if (d.take)
        await app.edit([{ op: 'contain', id: +d.take, container: null }], '取出物品', { select: [+d.take] })
      if (d.stow) app.stow(+d.stow, +d.index, +d.slot)
      if (d.layoutHull !== undefined) return app.generate('hulls', app.scene.issues[+d.layoutHull].rect)
      if (el.matches('.check-row')) {
        const issue = rowIssue(el)
        if (issue.rect) {
          app.select([], { keepTab: true })
          app.mode('rooms')
          view.fit(issue.rect, 0.1, 2)
          app.autoFit = false
          app.draw()
        } else if (issue.ids.length) app.select(issue.ids, { focus: true, keepTab: true })
      }
      if (d.scope !== undefined) await app.switchScope(+d.scope)
    })
  )
  right.addEventListener(
    'toggle',
    ({ target }) => {
      if (!target.open || !target.dataset.revision || target.querySelector('.change-details')) return
      app.run(async () => {
        const { items } = await call('history', { ...guard(app.scene), details: true, entry: +target.dataset.revision })
        if (!target.isConnected) return
        target.lastElementChild.innerHTML = items[0]?.objects ? changeDetails(items[0]) : '记录已过期'
      })
    },
    true
  )
  const checkTarget = '.check-row,details[data-findings]>summary'
  right.addEventListener('pointerover', (ev) => {
    const check = ev.target.closest(checkTarget)
    if (check && !check.contains(ev.relatedTarget)) flashCheck(check)
    const row = ev.target.closest('[data-select]')
    if (row && app.right === 'inspect') {
      view.hover = +row.dataset.select
      minimap()
      app.draw()
    }
  })
  right.addEventListener('pointerout', (ev) => {
    const check = ev.target.closest(checkTarget)
    if (check && !check.contains(ev.relatedTarget)) flashCheck(null)
  })
  right.addEventListener('focusin', (ev) => {
    if (ev.target.matches(checkTarget) && ev.target.matches(':focus-visible')) flashCheck(ev.target)
  })
  right.addEventListener('focusout', (ev) => {
    if (ev.target.matches(checkTarget) && !ev.relatedTarget?.matches(checkTarget)) flashCheck(null)
  })
  right.addEventListener('pointerleave', () => {
    flashCheck(null)
    view.hover = null
    minimap()
    app.draw()
  })
  right.addEventListener('scroll', requestIcons)
  right.addEventListener('toggle', requestIcons, true)
}
let flashFrame = 0
function rowIssue(row) {
  const { check, unimportant } = row.dataset
  return check !== undefined ? app.scene.issues[check] : app.scene.unimportantIssues[unimportant]
}
function flashCheck(row) {
  cancelAnimationFrame(flashFrame)
  let issue
  if (row?.matches('summary')) {
    const items = Array.from(row.parentElement.querySelectorAll('.check-row'), rowIssue)
    issue = {
      ids: [...new Set(items.flatMap((i) => (i.rect ? [] : i.ids)))],
      rects: items.filter((i) => i.rect).map((i) => i.rect),
    }
  } else if (row) issue = rowIssue(row)
  view.checkFocus = null
  if (!issue || (!issue.ids.length && !issue.rect && !issue.rects?.length)) {
    app.draw()
    return
  }
  const start = performance.now()
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
  const pulse = (time) => {
    if (!row.isConnected || app.right !== 'checks' || document.hidden) return flashCheck(null)
    view.checkFocus = { issue, alpha: reduced ? 1 : 0.64 + 0.36 * Math.cos(((time - start) * Math.PI) / 465) }
    app.draw()
    if (!reduced) flashFrame = requestAnimationFrame(pulse)
  }
  pulse(start)
}
export function clearArt() {
  art.clear()
}
export function searchParts(q = '') {
  filters.query = q
  filters.package = ''
  filters.category = ''
  filters.favorites = false
  app.left = 'parts'
  app.expand('left')
  renderLeft()
  $('#part-search').focus()
}
function requestIcons() {
  if (iconsQueued) return
  iconsQueued = requestAnimationFrame(() => {
    iconsQueued = 0
    drawIcons()
  })
}
function drawIcons() {
  art.beginFrame()
  for (const c of $$('canvas[data-pic]')) {
    const r = c.getBoundingClientRect()
    if (!r.width || !r.height || r.top > innerHeight + 100 || r.bottom < 0) continue
    const p = getPref(c.dataset.pic)
    if (!p) continue
    const ratio = Math.min(devicePixelRatio, 2)
    const w = c.clientWidth,
      h = c.clientHeight
    c.width = Math.ceil(w * ratio)
    c.height = Math.ceil(h * ratio)
    const g = c.getContext('2d')
    g.scale(ratio, ratio)
    g.imageSmoothingQuality = 'high'
    const item = (p.decorations || p.attachedSprite) && view.byId[c.dataset.picId]
    art.icon(g, p, 4, 3, w - 8, h - 6, item)
  }
}
export function renderLeft() {
  activeTab('left', app.left)
  const left = $('#left-content')
  if (app.left === 'layers') {
    layers()
    return
  }
  if (app.left === 'objects') {
    const rooms = Object.fromEntries(view.rooms.map((r) => [r.id, r.name + ' #' + r.id]))
    left.innerHTML = `<div class="filters">${searchBox('obj-search', '名称、标识符或 #ID', filters.objectQ)}
    <div class="row"><select data-filter="kind" aria-label="对象类型"><option value="">全部对象</option>${pickOptions(kinds, filters.kind)}</select>
    <select data-filter="room" aria-label="舱室"><option value="">全部舱室</option>${pickOptions(rooms, filters.room)}</select></div></div>
    <div class="part-count"></div><div class="list-scroll"></div>`
    updateObjects()
    return
  }
  const packages = Object.fromEntries(
    app.catalog.packages.filter((p) => p.count).map((p) => [p.name, p.name + ' (' + p.count + ')'])
  )
  const cats = new Set(Object.values(app.catalog.prefabs).map((p) => p.category))
  if (!Object.hasOwn(packages, filters.package)) filters.package = ''
  if (!cats.has(filters.category)) filters.category = ''
  const options = Object.fromEntries([...cats].sort().map((k) => [k, category[k] || k]))
  left.innerHTML = `<div class="filters"><div class="row">${searchBox('part-search', '搜索部件或标识符', filters.query)}
  <button title="仅显示收藏" aria-label="仅显示收藏" aria-pressed="${filters.favorites}" data-filter-btn="favorites" class="${filters.favorites ? 'starred' : ''}">${icon('star', 16)}</button></div>
  <div class="row"><select aria-label="部件类型" data-filter="category"><option value="">全部分类</option>${pickOptions(options, filters.category)}</select>
  <select aria-label="内容包" data-filter="package"><option value="">全部来源</option>${pickOptions(packages, filters.package)}</select></div></div>
  <div class="part-count"></div><div class="asset-scroll"></div>`
  updateParts()
}
function updateParts(preserve = false) {
  const container = $('.asset-scroll')
  if (!container) return
  const q = words(filters.query)
  let list = Object.values(app.catalog.prefabs).filter(
    (p) =>
      p.width > 0 &&
      p.height > 0 &&
      (!p.hidden || filters.hidden) &&
      (!filters.favorites || favs.has(p.key)) &&
      (!filters.category || p.category === filters.category) &&
      (!filters.package || filters.package === p.package) &&
      find(q, p.name, p.sourceName || '', p.key, p.tags, p.package, category[p.category], p.subcategory)
  )
  const score = (p) =>
    p.identifier === filters.query.toLowerCase() || p.name === filters.query
      ? -1
      : p.custom
        ? -0.5
        : common.includes(p.key)
          ? common.indexOf(p.key)
          : p.package === app.catalog.packages[0].name
            ? 100
            : 200
  list.sort((a, b) => score(a) - score(b))
  const title = filters.favorites
    ? '我的收藏'
    : filters.query
      ? '搜索结果'
      : filters.category || filters.package
        ? '筛选结果'
        : '常用优先'
  $('.part-count').innerHTML =
    `<code>${num(list.length)}</code><span>${title}</span><i class="spacer"></i>
      <button data-action="modules">${icon('boxes', 14)}组合库</button>
      <button data-filter-btn="hidden" aria-pressed="${filters.hidden}" title="包含游戏编辑器隐藏的部件">${icon(filters.hidden ? 'eye' : 'eye-off', 14)}${filters.hidden ? '含隐藏项' : '隐藏项'}</button>`
  if (!preserve) filters.size = 72
  const scroll = preserve ? container.scrollTop : 0
  function paint() {
    container.innerHTML = list.length
      ? `<div class="asset-grid">${list
          .slice(0, filters.size)
          .map(
            (p) =>
              `<button class="asset ${p.key === app.prefab ? 'active' : ''}" data-prefab="${esc(p.key)}" aria-pressed="${p.key === app.prefab}" aria-label="${esc(p.name + ' ' + p.key)}" draggable="true"><canvas data-pic="${esc(p.key)}"></canvas><span>${esc(p.name)}</span><i class="fav ${favs.has(p.key) ? 'on' : ''}" title="${favs.has(p.key) ? '取消收藏' : '添加收藏'}">${icon('star', 14)}</i>${p.package === app.catalog.packages[0].name ? '' : '<i class="origin-dot" aria-hidden="true"></i>'}</button>`
          )
          .join('')}</div>` + (filters.size < list.length ? '<button class="more">显示更多部件</button>' : '')
      : empty(filters.favorites ? '暂无收藏' : '没有匹配的部件')
    if (container.querySelector('.more'))
      container.querySelector('.more').onclick = () => {
        filters.size += 72
        paint()
      }
    requestIcons()
  }
  paint()
  container.scrollTop = scroll
  container.onscroll = () => {
    requestIcons()
    tipEvent()
  }
}
function updateObjects() {
  const q = words(filters.objectQ),
    room = +filters.room
  const list = app.scene.entities.filter(
    (e) =>
      (!filters.kind || filters.kind === entityType(e)) &&
      (!room || e.room === room || e.id === room) &&
      (q[0]?.startsWith('#')
        ? e.id === +q[0].slice(1)
        : find(q, e.name, e.id, e.identifier, e.layer, e.attrs.Tags || '', e.package))
  )
  list.sort((a, b) => a.id - b.id)
  $('.part-count').innerHTML =
    `<code>${num(list.length)}</code><span>个对象</span><i class="spacer"></i>${button('select-results', 'scan', '选中结果')}`
  app.results = list.map((e) => e.id)
  const box = $('.list-scroll')
  filters.objects = 100
  function paint() {
    box.innerHTML = list.length
      ? list
          .slice(0, filters.objects)
          .map((e) => {
            const detail = e.parent ? '存放于 #' + e.parent : e.identifier || e.attrs.spawn
            const state = view.selection.has(e.id) ? 'selected' : ''
            if (!getPref(e.key)?.sprite) return idRow(e, detail, state)
            return `<button class="obj-row ${state}" data-select="${e.id}" title="${esc(e.name)}  #${e.id}">
              <canvas data-pic="${esc(e.key)}" aria-hidden="true"></canvas><span>${esc(e.name)}
              <small>${esc(detail)}</small></span><code>#${e.id}</code></button>`
          })
          .join('') + (list.length > filters.objects ? '<button class="more">显示更多对象</button>' : '')
      : empty('没有匹配的对象')
    if (box.querySelector('.more'))
      box.querySelector('.more').onclick = () => {
        filters.objects += 100
        paint()
      }
    requestIcons()
  }
  paint()
  box.scrollTop = 0
  box.onscroll = requestIcons
}
export function objectSearch() {
  filters.objectQ = filters.kind = filters.room = ''
  app.left = 'objects'
  app.expand('left')
  renderLeft()
  $('#obj-search').focus()
}
export function refreshLeft() {
  if (app.left === 'layers') layers()
  if (app.left === 'objects') {
    const old = $('.list-scroll')?.scrollTop || 0
    renderLeft()
    $('.list-scroll').scrollTop = old
  }
  for (const b of $$('.asset[data-prefab]')) {
    const active = b.dataset.prefab === app.prefab
    b.classList.toggle('active', active)
    b.setAttribute('aria-pressed', String(active))
  }
}
function layers() {
  const scrollTop = $('#left-content .layers')?.scrollTop || 0
  const row = (key, name, count) => {
    const hidden = !view.layerVisible(key)
    const locked = view.locked.has(key)
    const showLabel = (hidden ? '显示' : '隐藏') + esc(name)
    const lockLabel = (locked ? '解锁' : '锁定') + esc(name)
    const glyph = key === '@Hidden' ? 'eye-off' : key.startsWith('@') ? icons[key.slice(1)] : 'layers'
    return `<div class="layer-row${hidden ? ' is-hidden' : ''}">${icon(glyph || 'layers', 15)}<span title="${esc(name)}">${esc(name)}</span><code>${num(count)}</code>
      <button title="${showLabel}" aria-label="${showLabel}" aria-pressed="${!hidden}" data-eye="${esc(key)}">${icon(hidden ? 'eye-off' : 'eye', 16)}</button>
      <button title="${lockLabel}" aria-label="${lockLabel}" aria-pressed="${locked}" data-lock="${esc(key)}">${icon(locked ? 'lock' : 'lock-open', 15)}</button></div>`
  }
  $('#left-content').innerHTML = `<div class="scroll layers">${section('类型图层', '可见 / 锁定')}
    ${Object.entries(kinds)
      .map(([k, title]) =>
        row('@' + k, title, (app.scene.counts[k] || 0) - (k === 'Item' ? app.scene.counts.Wire || 0 : 0))
      )
      .join('')}
    ${row('@Hidden', '游戏中隐藏的对象', app.scene.entities.filter((e) => e.hidden).length)}
    ${section('自定义图层', Object.keys(app.scene.layers).length)}
    ${
      Object.entries(app.scene.layers)
        .map(([k, n]) => row(k, k, n))
        .join('') || empty('暂无自定义图层', 'layers')
    }
    <div class="pad stack">${button('reset-layers', 'refresh-cw', '重置可见性与锁定', '', 'outline')}</div></div>`
  $('#left-content .layers').scrollTop = scrollTop
}
function summaryPanel() {
  const s = app.scene,
    m = s.meta
  const tier = s.kind === 'Player' && Number(m.tier) > 0 ? 'T' + m.tier : ''
  const title = s.display
    .split(' ')
    .map((word) => `<span>${esc(word)}</span>`)
    .join(' ')
  const brief = [types[s.kind], classes[m.class]].filter(Boolean).join('  /  ')
  const links = s.linked.length
    ? `<div class="attached"><button data-scope="-1" class="${s.scope < 0 ? 'active' : ''}">主艇</button>${s.linked.map((name, i) => `<button data-scope="${i}" class="${s.scope === i ? 'active' : ''}">${esc(name)}</button>`).join('')}</div>`
    : ''
  return `<section class="identity">
    <div class="overview-name"><div><div class="doc-label"><span>${esc(brief)}</span></div>
    <h2 class="${s.display.length > 13 ? 'long-name' : ''}" title="${esc(s.display)}">${title}</h2></div><div class="doc-tier">${tier ? esc(tier) : icon(icons[s.kind] || 'ship', 28)}</div></div>
    <div class="doc-sub"><code title="${esc(s.mainName)}.sub">${esc(s.mainName)}.sub</code><span>${esc(origin[s.origin])}</span></div>
    <div class="minimap" title="蓝图导航"><canvas id="navigator" aria-label="蓝图导航"></canvas><i class="mini-viewport" aria-hidden="true" hidden></i></div>
    <div class="mini-caption"><span>${icon('move-horizontal', 15)} ${Math.round(s.bounds[2])} px</span><span>${icon('move-vertical', 15)} ${Math.round(s.bounds[3])} px</span></div>
    ${links}
    </section>
    <div class="summary-actions">${button('properties', 'pencil', '编辑属性', '', 'outline')}${button('fit', 'focus', '全图', '', 'outline')}</div>
    <div class="room-head">${section('舱室导航', String(view.rooms.length).padStart(2, '0'))}${button('rooms', 'square-dashed', '', '舱室覆盖层')}</div>
    <div class="rooms">${view.rooms.map((e) => idRow(e)).join('') || empty('暂无舱室', 'square-dashed')}</div>`
}
export function minimap() {
  const c = $('#navigator')
  if (!c || !c.offsetWidth) return
  const w = c.clientWidth,
    h = c.clientHeight,
    t = devicePixelRatio
  if (c.width !== Math.floor(w * t)) c.width = w * t
  if (c.height !== Math.floor(h * t)) c.height = h * t
  const [x, y, rw, rh] = app.scene.bounds,
    z = Math.min((w - 18) / Math.max(rw, 1), (h - 16) / Math.max(rh, 1))
  const ox = (w - rw * z) / 2 - x * z,
    oy = (h - rh * z) / 2 + y * z
  const key = [app.scene.session, app.scene.revision, app.scene.scope, c.width, c.height, ...view.hidden].join('/')
  if (mini?.key !== key || mini.loading) {
    const pic = document.createElement('canvas')
    pic.width = c.width
    pic.height = c.height
    const ctx = pic.getContext('2d')
    ctx.scale(t, t)
    ctx.translate(ox, oy)
    ctx.scale(z, z)
    ctx.imageSmoothingQuality = 'high'
    const draw = (items, lookup) =>
      view.art.drawAll(
        ctx,
        items.filter((e) => view.visible(e) && !e.wire),
        view.prefabs,
        lookup
      )
    for (const child of view.children) {
      ctx.save()
      ctx.translate(child.pos[0], -child.pos[1])
      draw(child.entities, child.byId)
      ctx.restore()
    }
    draw(view.scene.entities, view.byId)
    mini = { key, pic, loading: view.art.pending.size > 0 }
    if (mini.loading)
      view.art.ready().then(() => {
        if (mini.key === key && mini.loading) minimap()
      })
  }
  const room = view.byId[view.hover]?.kind === 'Hull' ? view.byId[view.hover] : null
  if (mini.canvas !== c || mini.room !== room) {
    const g = c.getContext('2d')
    g.setTransform(t, 0, 0, t, 0, 0)
    g.clearRect(0, 0, w, h)
    g.drawImage(mini.pic, 0, 0, w, h)
    if (room) {
      const [a, b, l, k] = room.rect
      g.globalAlpha = 0.68
      g.fillStyle = getComputedStyle(c).getPropertyValue('--accent')
      g.fillRect(ox + a * z, oy - b * z, l * z, k * z)
      g.globalAlpha = 1
    }
    mini.canvas = c
    mini.room = room
  }
  const [a, b, l, k] = view.rect
  const X = Math.max(1, ox + a * z),
    Y = Math.max(1, oy - b * z),
    R = Math.min(w - 1, ox + (a + l) * z),
    B = Math.min(h - 1, oy + (k - b) * z)
  const mark = c.nextElementSibling
  mark.hidden = X >= R || Y >= B
  if (!mark.hidden)
    Object.assign(mark.style, { left: X + 'px', top: Y + 'px', width: R - X + 'px', height: B - Y + 'px' })
  c.onpointerdown = (ev) => {
    c.setPointerCapture(ev.pointerId)
    const pan = (event) => {
      view.cx = (event.offsetX - ox) / z
      view.cy = (oy - event.offsetY) / z
      app.navigate()
    }
    pan(ev)
    c.onpointermove = pan
    c.onlostpointercapture = () => {
      c.onpointermove = null
    }
  }
}
const fold = (name, html, isOpen = false, component = '') => {
  if (!html) return ''
  const heading = esc(name).replace(/  ·  (\d+)$/, '<span class="fold-count">  ·  $1</span>')
  return `<details ${isOpen ? 'open' : ''}><summary${component ? ' data-help-component="' + esc(component) + '"' : ''}>${heading}</summary><div class="fold-body">${html}</div></details>`
}
const buttons = () =>
  `<div class="actions">${button('focus', 'focus', '', '聚焦 (F)')}${button('copy-selection', 'copy', '', '复制选区 (Ctrl+C)')}${button('duplicate', 'plus', '', '创建副本 (Ctrl+D)')}${button('link', 'link-2', '', '关联对象')}${button('copy-info', 'braces', '', '复制对象信息')}${button('delete', 'trash-2', '', '删除 (Del)', 'danger')}</div>`
function transformButtons(canRotate = true) {
  return `<div class="transform-tools">${[
    ['rotation', 'rotate-cw', '旋转', 'T'],
    ['scale', 'expand', '缩放', 'Shift+T'],
  ]
    .map(([key, glyph, label, shortcut]) => {
      if (!canRotate && key === 'rotation') return ''
      const active = !!view.transform?.[key]
      return `<button type="button" data-action="transform-${key}" aria-pressed="${active}" class="${active ? 'active' : ''}" title="${label}选区 (${shortcut})">${icon(glyph, 15)}${label}选区</button>`
    })
    .join('')}</div>`
}
function many(list) {
  return `<div class="pad stack selection-overview"><h2>已选 <b>${num(list.length)}</b> 个对象</h2>${buttons()}
    ${selectionTools(app, list)}
    ${list.length === 2 && list.every(canOpenDevice) ? button('device-pair', 'panel-right', '并排查看', '并排查看 (E)', 'outline') : ''}
    ${list.some((e) => !e.parent && !e.wire) ? transformButtons() : ''}
    ${arrangementTools(app, list)}
    ${button('batch', 'sliders-horizontal', '批量修改属性', '', 'outline')}</div>${list
      .slice(0, 100)
      .map((e) => idRow(e, e.identifier))
      .join('')}`
}
function updateWireLocks() {
  for (const button of $$('[data-disconnect]')) {
    const wire = view.byId[button.dataset.disconnect]
    button.disabled = !wire || view.isLocked(wire) || view.layerHidden(wire)
    button.title = button.disabled ? '电线已隐藏、锁定或不存在' : '断开并删除电线'
  }
}
const lightFields = new Set(['ison', 'isactive', 'lightcolor', 'range', 'castshadows', 'drawbehindsubs'])

function brightnessSlider(rgba, room = false) {
  const level = rgba[3]
  const help = room ? helpFor('AmbientLight', 'Hull') : helpFor('LightColor', 'LightComponent')
  return `<label class="light-level" ${help}><span>亮度</span><input type="range" min="0" max="255"
    value="${level}" data-light-level aria-label="亮度"><output>${level}</output></label>`
}

function previewLevel(slider) {
  const e = view.byId[+$('.inspected').dataset.entity]
  const input = slider.parentElement.previousElementSibling.querySelector('[data-field]')
  const rgba = [...color(input.value)]
  rgba[3] = +slider.value
  input.value = rgba.join(',')
  slider.nextElementSibling.value = slider.value
  const { field, component, index } = input.dataset
  if (component) {
    const components = [...e.components]
    const i = components.findIndex((c) => c.name.toLowerCase() === 'lightcomponent' && c.index === +index)
    const row = components[i] || { name: component, index: +index, attrs: {} }
    components[i < 0 ? components.length : i] = { ...row, effective: { ...row.effective, color: rgba } }
    view.preview = { ...e, components }
  } else view.preview = { ...e, attrs: { ...e.attrs, [field]: input.value } }
  app.previewChange()
  return input
}

function lightControls(e) {
  if (!view.lighting || e.kind !== 'Item') return ''
  const defs = getPref(e.key)?.lights || []
  return defs
    .map((def, i) => {
      if (def.parent === 'wearable') return ''
      const l = lightSettings(e, def, i)
      const control = (key, value) => field(key, value, e, 'LightComponent', i)
      const rows =
        control('IsOn', l.on) +
        control('LightColor', l.color.join(',')) +
        brightnessSlider(l.color) +
        control('Range', l.range) +
        control('CastShadows', l.castShadows) +
        control('DrawBehindSubs', l.drawBehindSubs)
      return fold('灯光' + (defs.length > 1 ? ' · ' + (i + 1) : ''), rows, true, 'LightComponent')
    })
    .join('')
}

function arcSummary([lo, hi]) {
  return '朝向 ' + +((lo + hi) / 2).toFixed(1) + '°　跨度 ' + +(hi - lo).toFixed(1) + '°'
}

function arcControls(e) {
  if (!e.turret || e.parent) return ''
  const [lo, hi] = e.turret.limits
  const presets = [0, 90, 180, 270, 360]
    .map((span) => {
      const name = span === 0 ? '固定' : span === 360 ? '全周' : span + '°'
      const active = Math.abs(hi - lo - span) < 1e-6
      return `<button type="button" data-arc-span="${span}" aria-pressed="${active}" class="${active ? 'active' : ''}" title="保持朝向，调整为${name}">${name}</button>`
    })
    .join('')
  return fold(
    '射界',
    `<div class="arc-properties">
    <output class="arc-summary">${arcSummary([lo, hi])}</output>
    ${field('RotationLimits', [lo, hi].join(','), e, 'Turret', 0)}
    <div class="arc-presets">${presets}</div></div>`,
    true,
    'Turret'
  )
}

function firingControls(e) {
  return e.components
    .filter((c) => c.firing)
    .map(({ name, index, firing }) => {
      const title = name.toLowerCase() === 'electricaldischarger' ? '放电参数' : '射击参数'
      const rows = Object.entries(firing)
        .map(([key, value]) => field(key, value, e, name, index))
        .join('')
      return fold(title + (index ? ' · ' + (index + 1) : ''), rows, true, name)
    })
    .join('')
}

function blockedUpgrades(e) {
  const raw = Object.entries(e.attrs).find(([k]) => k.toLowerCase() === 'disallowedupgrades')?.[1] || ''
  return raw.split(',').map((key) => key.trim()).filter(Boolean)
}

function upgradeControls(e) {
  if (e.kind !== 'Item' && e.kind !== 'Structure') return ''
  const values = blockedUpgrades(e)
  const groups = e.upgradeCategories || []
  if (!groups.length && !values.length) return ''
  const blocked = new Set(values.map((v) => v.toLowerCase()))
  const option = ({ id, name, categories }) => {
    const inherited = e.kind === 'Item' && categories?.some((key) => blocked.has(key))
    const kind = categories ? 'module' : 'category'
    return `<label class="property upgrade-${kind}" ${helpFor(categories ? 'UpgradeModule' : 'UpgradeCategory', e.kind)}>
      <span class="key">${esc(name)}</span><input type="checkbox" data-upgrade="${esc(id)}"
        ${inherited || blocked.has(id) ? 'checked' : ''} ${inherited ? 'disabled' : ''}></label>`
  }
  const rows = groups
    .map((group) => (e.kind === 'Item' ? option(group) : '') + group.upgrades.map(option).join(''))
    .join('')
  const custom = `<label class="property" ${helpFor('DisallowedUpgrades', e.kind)}><span class="key">标识符</span>
    <input type="text" data-field="DisallowedUpgrades" value="${esc(values.join(','))}"></label>`
  return fold('禁止升级' + (values.length ? '  ·  ' + values.length : ''), rows + custom)
}

function rangeFields(component, a) {
  if (!a || a.readOnly) return []
  switch (component.toLowerCase()) {
    case 'motionsensor':
      return ['RangeX', 'RangeY', 'DetectOffset']
    case 'engine':
      return ['PropellerPos']
    case 'wificomponent':
      return ['Range']
    case 'electricaldischarger':
      return ['Range', 'RaycastRange']
    case 'triggercomponent':
      return a.Width > 0 && a.Height > 0 ? ['Width', 'Height', 'BodyOffset'] : ['Radius', 'BodyOffset']
    case 'entityspawnercomponent': {
      const fields = (prefix) => [
        prefix + (a[prefix + 'Shape'] === 'Circle' ? 'Radius' : 'Bounds'),
        prefix + 'Offset',
      ]
      return [...fields('SpawnArea'), ...(a.OnlySpawnWhenCrewInRange ? fields('CrewArea') : [])]
    }
    default:
      return []
  }
}

function rangeControls(e) {
  if (!e.ranges || e.parent) return ''
  const titles = {
    MotionSensor: '探测区',
    Engine: '螺旋桨',
    WifiComponent: '无线通信',
    ElectricalDischarger: '放电范围',
    TriggerComponent: '触发区',
    EntitySpawnerComponent: '生成与检测',
  }
  return Object.entries(e.ranges)
    .map(([component, values]) =>
      values
        .map((a, index) => {
          const rows = rangeFields(component, a)
            .map((k) => field(k, a[k], e, component, index))
            .join('')
          return fold(
            titles[component] + (values.length > 1 ? ' · ' + (index + 1) : ''),
            rows,
            view.mode !== 'wires',
            component
          )
        })
        .join('')
    )
    .join('')
}

export function syncRangeControls(op, restore = false) {
  for (const input of $$('.inspected input[data-field]')) {
    const { component, index, axis, field: key } = input.dataset
    if (component !== op.component || +(index || 0) !== (op.index || 0) || !(key in op.attrs)) continue
    const value = op.attrs[key]
    input.value = restore ? input.defaultValue : axis === undefined ? value : value[+axis]
  }
}

export function syncArcControls(limits) {
  const box = $('.arc-properties')
  if (!box || !limits) return
  box.querySelector('output').textContent = arcSummary(limits)
  for (const input of box.querySelectorAll('input[data-axis]')) input.value = limits[+input.dataset.axis]
  for (const preset of box.querySelectorAll('button')) {
    const active = Math.abs(limits[1] - limits[0] - Number(preset.dataset.arcSpan)) < 1e-6
    preset.classList.toggle('active', active)
    preset.setAttribute('aria-pressed', String(active))
  }
}

export function syncRotation(delta = 0, input) {
  const absolute = $('[data-rotation=absolute]')
  if (!absolute) return
  const relative = $('[data-rotation=relative]')
  if (absolute !== input) absolute.value = degrees(+absolute.defaultValue + delta)
  if (relative !== input) relative.value = delta
}

async function rotateInput(input, commit) {
  const id = +input.closest('.inspected').dataset.entity
  const e = view.byId[id]
  if (!e || !view.selection.has(id) || app.busy) return
  const value = input.valueAsNumber
  if (!Number.isFinite(value)) {
    view.transformDrag = { input }
    if (commit) {
      app.resetDrag()
      throw Error('请输入有效的旋转角度')
    }
    syncRotation(0, input)
    if (view.transformed) {
      view.transformed = null
      app.previewChange()
    }
    return
  }
  const base = rotationOf(e, getPref(e.key))
  const rotation = input.dataset.rotation === 'absolute' ? +angleDelta(base, value).toFixed(9) : value
  const op = { op: 'transform', ids: [id], rotation }
  if (commit) {
    view.transformDrag = null
    input.blur()
    try {
      if (rotation % 360) await app.edit([op], '旋转对象')
    } finally {
      syncRotation()
      app.resetDrag()
    }
    return
  }
  const draft = (view.transformDrag ??= { input })
  draft.rotation = rotation
  draft.next = op
  syncRotation(rotation, input)
  await previewSelection(app, draft)
}

function single(e) {
  const attrs = e.attrs
  const visual = ['Item', 'Structure'].includes(e.kind)
  const canRotate = visual && !e.wire && !e.parent && getPref(e.key)?.allowRotation !== false
  const r = e.kind === 'WayPoint' ? [attrs.x, attrs.y] : e.rect
  const pos = e.wire
    ? ''
    : '<div class="coordinates">' + r.map((value, i) => coordinate(value, i, e.kind)).join('') + '</div>'
  const keys =
    e.kind === 'WayPoint'
      ? [
          'spawn',
          ...(attrs.spawn?.toLowerCase() === 'exitpoint' ? ['exitpointsize'] : []),
          'job',
          'idcardtags',
          'Layer',
        ]
      : e.kind === 'Hull'
        ? ['RoomName', 'AmbientLight', 'IsWetRoom', 'water', 'Layer']
        : e.kind === 'Gap'
          ? ['horizontal', 'Layer']
          : [
              'Scale',
              'SpriteDepth',
              'Layer',
              'SpriteColor',
              'HiddenInGame',
              ...(e.kind === 'Item' && !e.wire ? ['conditionpercentage'] : []),
              ...(canOpenDevice(e) &&
              (getPref(e.key)?.allowedLinks?.length || e.links.some((n) => canOpenDevice(view.byId[n])))
                ? ['DisplaySideBySideWhenLinked']
                : []),
            ]
  const standard = keys
    .map((k) => {
      const key = Object.keys(attrs).find((a) => a.toLowerCase() === k.toLowerCase()) || k
      let v =
        (k === 'Scale' ? e.turret?.scale : null) ??
        attrs[key] ??
        {
          Scale: getPref(e.key)?.scale || 1,
          AmbientLight: '0,0,0,0',
          horizontal: e.horizontal,
          exitpointsize: '0,0',
          SpriteDepth: e.depth,
          HiddenInGame: false,
          SpriteColor: '255,255,255,255',
          conditionpercentage: 100,
          DisplaySideBySideWhenLinked: getPref(e.key)?.sideBySide ?? false,
        }[k] ??
        ''
      if (k === 'spawn')
        return `<label class="property" ${helpFor(key, e.kind)}><span class="key">生成类型</span><select data-field="spawn">${pickOptions({ Path: '路径点', Human: '船员', Enemy: '敌人', Cargo: '货物', Corpse: '遗体', Submarine: '潜艇', ExitPoint: '出口', Disabled: '禁用' }, v)}</select></label>`
      if (k === 'RoomName')
        return `<label class="property" ${helpFor(key, e.kind)}><span class="key">舱室名</span><input data-field="RoomName" list="room-options" value="${esc(v)}"></label><datalist id="room-options">${Object.entries(
          app.catalog.rooms
        )
          .map(([key, name]) => `<option value="${esc(key)}">${esc(name)}</option>`)
          .join('')}</datalist>`
      const row = field(key, v, e, null, 0, getPref(e.key))
      return k === 'AmbientLight' && view.lighting ? row + brightnessSlider(color(v), true) : row
    })
    .join('')
  const extra = Object.entries(attrs)
    .filter(
      ([k]) =>
        !protectedNames.test(k) &&
        !(visual && /^(disallowedupgrades|rotation)$/i.test(k)) &&
        !['x', 'y', 'width', 'height', ...keys].some((n) => n.toLowerCase() === k.toLowerCase())
    )
    .map(([k, v]) => field(k, v, e))
    .join('')
  const slots = app.device || e.circuit ? '' : inventorySlots(e, view)
  const stored = (app.device || e.circuit ? [] : e.contents || [])
    .filter((id) => view.byId[id])
    .map(
      (id) =>
        `<div class="row wire-link"><button data-select="${id}">#${id} ${esc(view.byId[id].name)}</button><button data-take="${id}" title="取出物品">${icon('arrow-up-from-line', 14)}</button></div>`
    )
    .join('')
  const endpoint = e.wire
    ? `<div class="pad stack">${e.endpoints.map((t) => terminal(view, t)).join('')}${button('route', 'route', '编辑线路节点', '', 'outline')}</div>`
    : ''
  return `<div class="inspected" data-entity="${e.id}">
    <div class="pad stack inspection-head"><div class="row entity-title"><div class="entity-pic">${visual ? '<canvas data-pic="' + esc(e.key) + '" data-pic-id="' + e.id + '"></canvas>' : icon(icons[e.kind], 27)}</div>
    <div><h2>${esc(e.name)}</h2><code title="${esc(e.identifier || e.kind)}"><b>#${e.id}</b> ${esc(e.identifier || e.kind)}</code></div></div>
    <div class="source-line"><span>${esc(getPref(e.key)?.custom ? '自定义贴图' : e.package || kinds[e.kind])}</span>${e.room ? `<span>${esc(view.byId[e.room]?.name)} #${e.room}</span>` : ''}</div>
    ${buttons()}${pos}
    ${!e.parent && !app.device && canOpenDevice(e) ? deviceButton(e) : ''}
    ${visual && !e.wire && !e.parent ? transformButtons(canRotate) : ''}
    ${canRotate ? rotationFields(degrees(rotationOf(e, getPref(e.key))), view.transform) : ''}
    ${visual && !e.wire ? '<div class="actions">' + button('flipX', 'flip-horizontal-2', '', '水平翻转') + button('flipY', 'flip-vertical-2', '', '垂直翻转') + (canRotate ? button('rotateL', 'rotate-ccw', '', '逆时针 15°') + button('rotateR', 'rotate-cw', '', '顺时针 15°') : '') + '</div>' : ''}
    ${visual && getPref(e.key)?.sprite && getPref(e.key)?.skinBase !== '' ? '<div class="appearance">' + button('skin', 'image', '更换贴图') + (getPref(e.key)?.skinBase ? button('restore-skin', 'rotate-ccw', '恢复原图') : '') + '</div>' : ''}
    </div>
    ${e.parent && view.byId[e.parent] ? idRow(view.byId[e.parent], '所在容器') : ''}
    ${selectionTools(app, [e])}
    ${arrangementTools(app, [e])}
    ${endpoint}
    ${arcControls(e)}
    ${visual ? '<div id="weapon-settings"></div>' : ''}
    ${rangeControls(e)}
    ${lightControls(e)}
    ${fold('接线端口  ·  ' + (e.pins?.length || 0), app.device ? '' : connections(app, e), view.mode === 'wires' || !!app.connecting)}
    ${fold('库存  ·  ' + (e.contents?.length || 0), slots + fold('物品明细', stored), true)}
    ${fold('基本属性', standard, !!app.device || view.mode !== 'wires')}
    ${fold(
      '关联对象',
      e.links
        .filter((n) => view.byId[n])
        .map((n) => idRow(view.byId[n]))
        .join(''),
      true
    )}
    ${fold('其他属性', extra)}<div id="components"></div></div>`
}
function deviceButton(e) {
  if (e.circuit) return button('device-circuit', 'cpu', '打开电路盒', '编辑内部电路', 'outline')
  const panel = instrumentKind(e)
  return button('device-open', panel ? 'sliders-horizontal' : 'box', panel ? '打开仪表' : '打开设备', '使用设备 (E)', 'outline')
}
function restoreNumberFocus(root, active) {
  if (!active || document.activeElement !== document.body) return
  for (const input of root.querySelectorAll('input[type="number"]')) {
    if (
      ['dim', 'field', 'component', 'index', 'axis', 'rotation'].every((key) => input.dataset[key] === active.dataset[key])
    ) {
      input.focus({ preventScroll: true })
      return
    }
  }
}
async function loadComponents(e, active, scrollTop) {
  const box = $('#components')
  const {
    items: [item],
    revision,
  } = await call('inspect', { id: e.id })
  if (!box.isConnected || revision !== app.scene.revision) return
  const weapons = $('#weapon-settings')
  if (weapons) weapons.innerHTML = firingControls(item) + upgradeControls(item)
  const groups = item.components
    .map((c) => {
      const light =
        view.lighting && c.name.toLowerCase() === 'lightcomponent' && getPref(e.key)?.lights?.[c.index]
      const group = Object.keys(e.ranges || {}).find((k) => k.toLowerCase() === c.name.toLowerCase())
      const promoted =
        !e.parent && group ? rangeFields(group, e.ranges[group][c.index]).map((k) => k.toLowerCase()) : []
      if (c.firing) promoted.push(...Object.keys(c.firing).map((k) => k.toLowerCase()))
      const rows = Object.entries(c.attrs)
        .filter(([k]) => !promoted.includes(k.toLowerCase()))
        .filter(
          ([k]) =>
            !(
              e.turret &&
              !e.parent &&
              c.name.toLowerCase() === 'turret' &&
              !c.index &&
              k.toLowerCase() === 'rotationlimits'
            )
        )
        .filter(([k]) => !light || light.parent === 'wearable' || !lightFields.has(k.toLowerCase()))
        .filter(([k]) => !protectedNames.test(k) && !(c.name.toLowerCase() === 'section' && k === 'i'))
        .map(([k, v]) => field(k, c.loaded?.[k] ?? v, e, c.name, c.index))
        .join('')
      return fold(componentName(c.name) + (c.index ? ' · ' + (c.index + 1) : ''), rows, false, c.name)
    })
    .join('')
  const neighbors =
    item.passages
      ?.map((p) =>
        view.byId[p.room] ? idRow(view.byId[p.room], '通过间隙 #' + p.gap) : idRow(view.byId[p.gap], '通向舱外')
      )
      .join('') || ''
  const devices = item.occupants?.map((id) => idRow(view.byId[id])).join('') || ''
  box.innerHTML =
    fold('相邻舱室及出口', neighbors, true) +
    fold('舱内设备 · ' + (item.occupants?.length || 0), devices) +
    (groups ? section('组件参数', item.components.length) + groups : '') +
    `<div class="pad stack">${button('xml', 'file-code', '查看对象 XML', '', 'outline')}</div>`
  restoreFolds()
  if (scrollTop) $('#right-content').scrollTop = scrollTop
  restoreNumberFocus(box.closest('.inspected'), active)
}
async function propertyChange(node) {
  if (node.id === 'wire-type') {
    app.chooseWire(node.value)
    return
  }
  const id = +$('.inspected')?.dataset.entity
  if (!id) return
  const e = view.byId[id],
    op = { op: 'set', id }
  let operations = [op]
  const { dim, field, component, index, upgrade } = node.dataset
  if (upgrade) {
    const checked = node.checked
    operations = () => {
      const values = blockedUpgrades(view.byId[id]).filter((key) => key.toLowerCase() !== upgrade)
      if (checked) values.push(upgrade)
      return [{ op: 'set', id, attrs: { DisallowedUpgrades: values } }]
    }
  } else if (dim !== undefined) {
    if (!node.value || !Number.isInteger(Number(node.value))) {
      renderRight(true)
      throw Error('请输入整数坐标或尺寸')
    }
    if (e.kind === 'WayPoint') op.attrs = { [dim === '0' ? 'x' : 'y']: +node.value }
    else {
      const value = +node.value
      operations = () => {
        const current = view.byId[id]
        const rect = storedRect(current),
          p = getPref(current.key)
        if (p && ((dim === '2' && !p.resizeX) || (dim === '3' && !p.resizeY))) {
          const n = (value * p.scale) / (rect[+dim] || (dim === '2' ? p.width : p.height))
          const min = current.kind === 'Structure' ? 0.1 : (p.minScale ?? 0.01)
          op.attrs = { Scale: clamp(Math.ceil(n * 1e6) / 1e6, min, p.maxScale ?? 10) }
        } else {
          rect[+dim] = value
          op.attrs = { rect }
        }
        return [op]
      }
    }
  } else if (field) {
    if (node.type === 'number' && (!node.value || !Number.isFinite(+node.value))) {
      renderRight(true)
      throw Error(`${propertyName(field, component || e.kind)}需要有效数字`)
    }
    const val =
      node.dataset.axis === undefined
        ? node.type === 'checkbox'
          ? node.checked
          : node.value
        : [...node.closest('.numeric-vector').querySelectorAll('input')].map((input) => input.value).join(',')
    op.attrs = { [field]: val }
    if (component) Object.assign(op, { component, index: +index })
    if (e.turret && component === 'Turret' && field === 'RotationLimits') {
      const [lo, hi] = e.turret.limits
      const a = +node.value
      const value = +node.dataset.axis ? clamp(a, lo, lo + 360) : clamp(a, hi - 360, hi)
      op.attrs.RotationLimits = +node.dataset.axis ? [lo, value] : [value, hi]
    }
  } else return
  pendingFields++
  try {
    const label = upgrade ? '禁止升级' : field ? propertyName(field, component) : '位置与尺寸'
    await app.edit(operations, '修改 ' + label)
  } catch (err) {
    renderRight(true)
    throw err
  } finally {
    pendingFields--
  }
}
const operationLabels = {
  add: '添加对象',
  move: '移动对象',
  transform: '变换选区',
  set: '修改属性',
  meta: '修改蓝图属性',
  connect: '接线',
  rewire: '改接电线',
  route: '修改线路',
  link: '修改关联',
  contain: '移动库存物品',
  stock: '放入物品',
  remove: '删除对象',
  duplicate: '创建副本',
  paste: '粘贴对象',
  skin: '更换贴图',
}
function filterHistory(source) {
  for (const row of $$('.log-entry')) row.hidden = !!source && row.dataset.source !== source
}
function historySource(by) {
  return by === '界面' ? '手动编辑' : by
}
function historyEntry(entry) {
  const actions = entry.label.split(' · ')
  const title = actions
    .filter((part, i) => !Object.hasOwn(operationLabels, part) || actions.indexOf(part) === i)
    .map((part) => (Object.hasOwn(operationLabels, part) ? operationLabels[part] : part))
    .join(' · ')
  const counts = [
    ['新增', entry.created],
    ['修改', entry.changed],
    ['删除', entry.deleted],
  ]
    .filter(([, count]) => count > 0)
    .map(([label, count]) => `<span>${label} ${num(count)}</span>`)
    .join('')
  const caption = `<strong>${esc(title)}</strong><div class="changes"><small>${esc(historySource(entry.by))}</small>${counts}
    ${entry.batch ? `原修改 R${entry.batch}` : ''}${entry.approvedBy ? '<span>已审阅</span>' : ''}</div>`
  const body = entry.created != null
    ? `<details data-revision="${entry.revision}"><summary><div>${caption}</div></summary><div>读取中…</div></details>`
    : `<div>${caption}</div>`
  return `<div class="log-entry" data-source="${esc(entry.by)}"><code>R${entry.revision}</code>${body}</div>`
}
let foldState = {}
const foldKey = (d) => d.dataset.findings || d.firstElementChild.textContent.split('  ·  ')[0]
function restoreFolds() {
  $$('#right-content details').forEach((d) => {
    const key = foldKey(d)
    if (key in foldState) d.open = foldState[key]
  })
}
export function renderRight(preserve = false) {
  if (view.transformDrag?.input) app.resetDrag()
  if (view.checkFocus) flashCheck(null)
  activeTab('right', app.right)
  renderDevice(app)
  const node = $('#right-content'),
    list = selected(),
    s = app.scene
  if (preserve && pendingFields > 1 && list.length === 1 && +$('.inspected')?.dataset.entity === list[0].id)
    return
  const top = preserve ? node.scrollTop : 0
  const active = preserve ? node.querySelector('input[type="number"]:focus') : null
  const previousId = node.querySelector('.inspected')?.dataset.entity
  foldState = {}
  if (preserve) for (const d of node.querySelectorAll('details')) foldState[foldKey(d)] = d.open
  const checks = $('[data-right=checks]')
  checks.innerHTML = '检查' + (s.issues.length ? ' <small>' + s.issues.length + '</small>' : '')
  if (app.right === 'history') {
    const sources = new Set(s.activity.map((row) => row.by))
    const source = $('#history-source')?.value
    const options = { '': '全部来源' }
    for (const by of sources) options[by] = historySource(by)
    node.innerHTML =
      `<div class="pad row history-actions">${button('undo', 'undo-2', '撤销', '', 'outline')}${button('redo', 'redo-2', '重做', '', 'outline')}</div>` +
      (sources.size > 1 ? `<select id="history-source" aria-label="筛选修改来源">${pickOptions(options, source)}</select>` : '') +
      (s.activity.map(historyEntry).join('') || empty('还没有修改记录', 'history'))
    if (source && sources.has(source)) filterHistory(source)
  } else if (app.right === 'checks') {
    node.innerHTML =
      section('蓝图检查', s.issues.length + ' 项') +
      (groupedIssues(s.issues, s.unimportantIssues, app.generate) || empty('检查通过', 'circle-check')) +
      `<div class="pad stack">${button('packages', 'package', '检查 Mod 资源', '', 'outline')}</div>`
    restoreFolds()
  } else if (view.analysis?.wires) {
    node.innerHTML = analysisPane(view)
  } else if (app.prefab) {
    const p = getPref(app.prefab)
    node.innerHTML = `<div class="pad stack preview-part"><div class="preview-pic"><canvas data-pic="${esc(p.key)}"></canvas></div>
    <div><h2>${esc(p.name)}</h2><code>${esc(p.identifier)}</code></div>
    <div class="preview-meta"><strong>${p.width} × ${p.height} px</strong><small>${esc(p.custom ? '自定义贴图' : p.package)}</small></div>
    ${p.description ? '<p>' + esc(p.description) + '</p>' : ''}
    ${button('select', 'x', '取消放置', '', 'outline')}</div>`
  } else {
    node.innerHTML =
      analysisPane(view) + (list.length > 1 ? many(list) : list.length ? single(list[0]) : summaryPanel())
    if (!preserve && list.length === 1 && String(list[0].id) !== previousId) {
      reveal(node.querySelector('.entity-title'), { clipPath: 'inset(0 94% 0 0)', opacity: 0.55 }, 310)
    }
    if (list.length === 1) app.run(() => loadComponents(list[0], active, top))
    restoreFolds()
    updateWireLocks()
    restoreNumberFocus(node, active)
    minimap()
  }
  node.scrollTop = top
  requestIcons()
  $$('[data-action=undo]').forEach((b) => (b.disabled = !s.canUndo))
  $$('[data-action=redo]').forEach((b) => (b.disabled = !s.canRedo))
}
