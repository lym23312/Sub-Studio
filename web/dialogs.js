import { helpFor } from './property-hints.js'
import { propertyName, slotLabel } from './zh.js'
import { requestStore, slotRule, slotAccepts } from './inventory.js'
import {
  $,
  $$,
  esc,
  icon,
  types,
  classes,
  icons,
  origin,
  pickOptions,
  searchBox,
  empty,
  num,
  actionBtn,
  toast,
  dialog,
  close,
  download,
  copyText,
  blobFrom64,
} from './ui.js'
import { call, guard } from './client.js'
import { modes, snapshot } from './view.js'
import { Art } from './art.js'
import { circuitSnapshot } from './box-graph.js'
import { modLoader } from './mods.js'
import { initSaveFields, saveFields } from './save-options.js'
import { fileData } from './import-files.js'

let app
const cancel = actionBtn('close', '', '取消', '', 'outline')
const ok = (text, ic = 'check') => `<button class="solid" id="confirm">${icon(ic)}${esc(text)}</button>`
function on(selector, run) {
  $(selector).onclick = (ev) =>
    app.run(async () => {
      const btn = ev.currentTarget
      btn.disabled = true
      try {
        await run(ev)
      } finally {
        btn.disabled = false
      }
    })
}
export function initDialogs(editor) {
  app = editor
}
export function saveModule(ids) {
  const stamp = guard(app.scene)
  dialog('存为组合', `<label class="field">组合名称<input id="module-name" maxlength="30" autofocus></label>
    <label class="field">备注<input id="module-description" maxlength="240"></label>`, cancel + ok('保存', 'save'))
  $('#module-name').focus()
  on('#confirm', async () => {
    const name = $('#module-name').value.trim()
    if (!name) throw Error('请填写组合名称')
    const result = await call('module_save', {
      ...stamp, ids, name, description: $('#module-description').value.trim(), dryRun: false,
    })
    close()
    const excluded = result.externalWires ? ` · 已排除 ${result.externalWires} 根外接线` : ''
    toast(`已保存「${name}」${excluded}`, false, 'boxes')
  })
}

function moduleSource(item) {
  const source = item.origin === 'vanilla' ? origin.vanilla : item.source
  return item.enabled === false ? source + ' · 未启用' : source
}

async function moduleImage(item, scene, art) {
  const box = item.count === 1 && scene.entities.find((e) => e.id === item.selected[0])?.circuit
  const size = { width: 1440, height: 864 }
  if (box && (box.wires.length || box.components.length))
    return circuitSnapshot(scene, app.catalog, { ...size, ids: item.selected }, art, false)
  const kinds = new Set(scene.entities.map((e) => e.kind))
  const mode = item.wires ? 'wires' : kinds.has('WayPoint') ? 'paths' : kinds.has('Hull') ? 'rooms' : 'design'
  return snapshot(scene, app.catalog, { ...size, mode, rulers: false, pad: 0.1 }, art)
}

export async function modules(point, initial = 'saved', upload) {
  const base = app.scene
  const [x, y] = point || [Math.round(app.view.cx), Math.round(app.view.cy)]
  const canSave = base.hasDocument && app.getIds().some((id) => !app.view.byId[id].wire)
  const sources = { saved: '我的组合', game: '游戏组合' }
  if (upload) sources.file = 'XML 文件'
  const tabs = Object.entries(sources).map(([id, name]) =>
    `<button data-module-source="${id}">${name}</button>`).join('')
  const body = `<div class="module-tools row">
      <div class="tabs" role="group" aria-label="组合来源">${tabs}</div>
      <i class="spacer"></i>
      <button id="module-reload" title="刷新列表" aria-label="刷新组合">${icon('refresh-cw', 16)}</button>
      <button id="module-xml" class="outline">${icon('upload', 16)}打开 XML</button>
      <input type="file" id="module-file" accept=".xml" hidden>
    </div>
    <div class="module-layout">
      <div class="module-list">
        ${searchBox('module-filter', '搜索组合')}
        <div class="module-filters row" hidden>
          <select id="module-origin" aria-label="筛选来源"></select>
          <button id="module-hidden" aria-label="显示隐藏组合" title="包含游戏编辑器隐藏的组合" aria-pressed="false">${icon('eye-off',16)}</button>
        </div>
        <div class="scroll" role="listbox" aria-label="组合"></div>
      </div>
      <div class="module-preview" hidden>
        <button class="scan-window lib-stage" aria-label="放大预览"></button>
        <div class="row"><strong class="truncate"></strong>
          <button id="remove-module" title="删除组合" aria-label="删除组合">${icon('trash-2', 15)}</button></div>
        <p class="module-note" hidden></p>
        <p class="module-missing" hidden></p>
      </div>
    </div>
    <details id="module-warnings" hidden></details>`
  const actions = (canSave ? actionBtn('save-module', 'plus', '保存所选') : '') +
    `<div class="module-import row" hidden>
      <input id="assembly-name" aria-label="存入组合库的名称" title="存入组合库的名称" placeholder="组合名称" maxlength="30">
      <button id="import-module" class="${base.hasDocument ? 'outline' : 'solid'}">${icon('save', 16)}存入组合库</button>
    </div>
    <i class="spacer"></i>` + (base.hasDocument ? cancel + ok('插入', 'plus') : actionBtn('close', '', '关闭', '关闭', 'outline'))
  const modal = dialog('组合库', body, actions, 'module-library')
  const layout = $('.module-layout')
  const rows = $('.module-list .scroll'), preview = $('.module-preview')
  const search = $('#module-filter'), originFilter = $('#module-origin')
  const hidden = $('#module-hidden')
  const stage = preview.querySelector('.lib-stage')
  const submit = $('#confirm'), remove = $('#remove-module')
  const name = $('#assembly-name'), store = $('#import-module'), file = $('#module-file')
  const warnings = $('#module-warnings')
  const art = new Art()
  let items = [], current, source, request
  function expand(enlarged) {
    modal.classList.toggle('module-expanded', enlarged)
    stage.setAttribute('aria-label', enlarged ? '缩小预览' : '放大预览')
  }
  stage.onclick = () => expand(!modal.classList.contains('module-expanded'))

  function reference(item) {
    return item.key ? { assemblyKey: item.key, token: item.token, ...(source === 'file' ? upload : {}) }
      : { module: item.name, token: item.token }
  }
  async function select(row) {
    const next = row && items[+row.dataset.index]
    rows.querySelector('[aria-selected=true]')?.setAttribute('aria-selected', 'false')
    row?.setAttribute('aria-selected', 'true')
    preview.hidden = !next
    $('.module-import').hidden = !next?.key
    if (current === next) return
    current = next
    modal.querySelector('.dialog-error')?.remove()
    if (submit) submit.disabled = true
    stage.disabled = store.disabled = true
    stage.replaceChildren()
    if (!next) return
    name.value = next.suggestedName || next.name
    preview.querySelector('strong').textContent = next.name
    const note = preview.querySelector('.module-note')
    note.textContent = next.description
    note.hidden = !next.description
    const missing = preview.querySelector('.module-missing')
    missing.hidden = !next.missing?.length
    missing.textContent = missing.hidden ? '' : '请启用包含下列部件的 Mod · ' + next.missing.join('、')
    const args = next.key ? reference(next) : { name: next.name }
    const visible = () => current === next && stage.isConnected
    try {
      const scene = await call('module_get', { ...args, scene: true })
      if (!visible()) return
      if (scene.module.token !== next.token) throw Error('组合已变化，请刷新列表')
      store.disabled = false
      const shot = await moduleImage(next, scene, art)
      if (!visible()) return
      const image = new Image()
      image.alt = next.name
      image.src = 'data:image/png;base64,' + shot.png
      stage.replaceChildren(image)
      stage.disabled = false
      if (submit) submit.disabled = !missing.hidden
    } catch (error) {
      if (visible()) throw error
    }
  }
  function filter(preferred) {
    const q = search.value.trim().toLowerCase()
    const showHidden = source !== 'game' || hidden.getAttribute('aria-pressed') === 'true'
    rows.innerHTML = items.map((item, i) => {
      if (item.hidden && !showHidden) return ''
      if (originFilter.value && item.origin !== originFilter.value) return ''
      if (![item.name, item.description, item.source, item.identifier].join(' ').toLowerCase().includes(q)) return ''
      const count = `${item.count} 个对象` + (item.wires ? ` · ${item.wires} 根电线` : '')
      const detail = [item.key && moduleSource(item), count].filter(Boolean).join(' · ')
      const missing = item.missing?.length ? icon('triangle-alert', 15) : ''
      return `<button class="library-entry" role="option" data-index="${i}" title="${esc(item.name + '\n' + detail)}">
        ${icon(item.wires ? 'cpu' : 'boxes')}<span class="lib-name"><strong class="truncate">${esc(item.name)}</strong>
        <span class="tiny">${esc(detail)}</span></span>${missing}</button>`
    }).join('') || empty(source === 'saved' && !items.length ? '组合库为空' : '没有匹配的组合', 'boxes')
    const index = preferred ? items.findIndex((item) => (item.key || item.name) === preferred) : -1
    const active = index >= 0 && rows.querySelector(`[data-index="${index}"]`)
    const target = active || rows.querySelector('[data-index]')
    target?.scrollIntoView({ block: 'nearest' })
    return select(target)
  }
  async function load(tab, preferred) {
    const reload = source === tab
    const previousOrigin = reload ? originFilter.value : ''
    source = tab
    expand(false)
    layout.classList.remove('empty-library')
    modal.querySelector('.dialog-error')?.remove()
    for (const button of modal.querySelectorAll('[data-module-source]')) {
      const selected = button.dataset.moduleSource === tab
      button.classList.toggle('active', selected)
      button.setAttribute('aria-pressed', String(selected))
    }
    if (canSave) modal.querySelector('[data-action=save-module]').hidden = tab !== 'saved'
    if (submit) submit.disabled = true
    remove.hidden = tab !== 'saved'
    if (!reload) search.value = ''
    originFilter.replaceChildren()
    originFilter.parentElement.hidden = warnings.hidden = true
    warnings.open = false
    items = []
    select(null)
    rows.innerHTML = empty('正在读取组合…', 'boxes')
    search.focus()
    const args = tab === 'file' ? upload : tab === 'game' ? { source: 'game' } : {}
    const pending = call('module_list', args)
    request = pending
    let result
    try {
      result = await pending
    } catch (error) {
      if (request !== pending || !stage.isConnected) return
      rows.replaceChildren()
      throw error
    }
    if (request !== pending || !stage.isConnected) return
    items = result.items
    layout.classList.toggle('empty-library', tab === 'saved' && !items.length)
    if (tab === 'game') {
      const labels = { local: '本地 Mod', mod: '创意工坊', vanilla: '原版' }
      const choices = Object.entries(labels).filter(([key]) => items.some((item) => item.origin === key))
      originFilter.innerHTML = '<option value="">全部来源</option>' + pickOptions(Object.fromEntries(choices), previousOrigin)
      hidden.hidden = !items.some((item) => item.hidden)
      originFilter.parentElement.hidden = hidden.hidden && choices.length < 2
    }
    if (result.warnings.length) {
      warnings.innerHTML = `<summary>读取提示 · ${result.warnings.length}</summary>` +
        result.warnings.map((w) => `<p class="notice">${esc(w)}</p>`).join('')
      warnings.hidden = false
    }
    await filter(preferred)
  }
  for (const button of modal.querySelectorAll('[data-module-source]'))
    button.onclick = () => {
      if (source !== button.dataset.moduleSource) app.run(() => load(button.dataset.moduleSource))
    }
  hidden.onclick = () => app.run(() => {
    const enabled = hidden.getAttribute('aria-pressed') !== 'true'
    hidden.setAttribute('aria-pressed', String(enabled))
    hidden.innerHTML = icon(enabled ? 'eye' : 'eye-off', 16)
    return filter(current?.key)
  })
  $('#module-reload').onclick = () => app.run(() => load(source, current?.key || current?.name))
  $('#module-xml').onclick = () => file.click()
  file.onchange = () => app.run(() => {
    const xml = file.files[0]
    file.value = ''
    if (xml && !/\.xml$/i.test(xml.name)) throw Error('请选择 .xml 组合文件')
    return app.importFile(xml, point)
  })
  rows.onclick = (ev) => {
    const row = ev.target.closest('[data-index]')
    if (row) app.run(() => select(row))
  }
  search.oninput = originFilter.onchange = () => app.run(() => filter())
  search.onkeydown = (ev) => {
    if (ev.key === 'Enter' && !ev.isComposing && !submit && current?.key) store.click()
    if (!['ArrowUp', 'ArrowDown'].includes(ev.key)) return
    const active = rows.querySelector('[aria-selected=true]')
    const row = ev.key === 'ArrowDown' ? active?.nextElementSibling : active?.previousElementSibling
    if (row) {
      ev.preventDefault()
      row.scrollIntoView({ block: 'nearest' })
      app.run(() => select(row))
    }
  }
  name.onkeydown = (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing) return
    ev.preventDefault()
    ev.stopPropagation()
    store.click()
  }
  on('#remove-module', () => {
    const { name, token } = current
    dialog('删除组合', `<p>删除「${esc(name)}」？</p>`, cancel + ok('删除', 'trash-2'))
    $('#modal .dialog-actions [data-action=close]').focus()
    on('#confirm', async () => {
      await call('module_delete', { name, token, dryRun: false })
      await modules(point)
    })
  })
  on('#import-module', async () => {
    if (!current?.key) return
    if (!name.value.trim()) throw Error('请填写组合名称')
    const result = await call('module_import', {
      ...guard(base), ...reference(current), name: name.value.trim(), dryRun: false,
    })
    if (stage.isConnected) await load('saved', result.module.name)
  })
  if (submit) on('#confirm', async () => {
    const item = current
    await app.edit([{ op: 'paste', ...reference(item), x, y }], '插入组合 · ' + item.name, {
      expected: base, selectPasted: true,
    })
    if (stage.isConnected) close()
  })
  await load(initial)
}
function confirmAction(title, text, btn, run) {
  dialog(title, `<p>${esc(text)}</p>`, cancel + ok(btn))
  on('#confirm', async () => {
    close()
    await run()
  })
}
export async function openDoc(action, params) {
  async function next(discard) {
    await call(action, { ...guard(app.scene), ...params, discard })
    close()
    await app.refresh(true)
  }
  if (app.scene.dirty)
    confirmAction('放弃当前修改？', `「${app.scene.mainName}」的未保存修改将丢失。`, '放弃并继续', () =>
      next(true)
    )
  else await next(false)
}
async function reviewLinked(request, owner) {
  const result = await call('replace_linked', { ...request, dryRun: true, image: true })
  if (!owner.isConnected || !$('#modal').open) return
  const { name, oldName, kind, count, mainPort, childPort, ports, preview, token } = result
  const dock = ports.length > 1
    ? `<select id="linked-port" aria-label="新艇对接口">${ports.map((id) =>
      `<option value="${id}" ${id === childPort ? 'selected' : ''}>#${id}</option>`).join('')}</select>`
    : '#' + childPort
  const modal = dialog(
    '替换关联艇',
    `<div class="linked-names"><span>${esc(oldName)}</span>${icon('arrow-right')}<strong>${esc(name)}</strong></div>
    ${preview ? `<div class="scan-window"><img alt="新艇预览" src="data:image/png;base64,${esc(preview)}"></div>` : ''}
    <div class="linked-info"><span>${esc(types[kind])} · ${num(count)} 个对象</span>
      ${mainPort == null ? '' : `<label>主艇 #${mainPort} ${icon('link-2', 16)} 新艇 ${dock}</label>`}</div>`,
    '<button id="linked-back">重新选择</button><span class="spacer"></span>' + cancel + ok('替换'),
    'medium linked-review'
  )
  on('#linked-back', () => library(true))
  const port = $('#linked-port')
  const confirm = $('#confirm')
  if (port) port.onchange = () => app.run(async () => {
    confirm.disabled = port.disabled = true
    try {
      await reviewLinked({ ...request, port: Number(port.value) }, port)
    } finally {
      port.disabled = false
    }
  })
  on('#confirm', async () => {
    if (port) port.disabled = true
    try {
      await call('replace_linked', { ...request, token, dryRun: false })
      if (confirm.isConnected) close()
      await app.refresh()
    } finally {
      if (port) port.disabled = false
    }
  })
  modal.querySelector('.dialog-actions [data-action=close]').focus()
}
export async function library(replacing = false) {
  const target = replacing && { ...guard(app.scene), scope: app.scene.scope }
  const kinds = replacing ? { Shuttle: types.Shuttle, Player: types.Player } : types
  const intro = `<div class="library-filters">${searchBox('lib-search', '名称、文件名或 Mod')}
    <select id="lib-kind" aria-label="蓝图类型"><option value="">全部类型</option>${pickOptions(kinds, replacing ? app.scene.kind : '')}</select>
    <select id="lib-source" aria-label="蓝图来源"><option value="">全部来源</option>${pickOptions({ project: origin.project, local: origin.local, extracted: origin.extracted, vanilla: origin.vanilla, mod: origin.mod }, '')}</select>
    <button type="button" id="lib-layout" class="outline" aria-label="缩略图网格"></button>
    ${actionBtn('refresh-library', 'refresh-cw', '', '刷新蓝图库', 'outline')}</div>`
  const m = dialog(
    replacing ? '替换关联艇 · ' + app.scene.meta.name : '蓝图库',
    intro +
      `<div class="library-layout">
      <div id="library-grid" class="scroll">${empty('正在读取蓝图库…', 'library')}</div>
      <div id="library-preview" hidden></div>
    </div>`,
    '<span id="lib-count"></span><span class="spacer"></span>' +
      (replacing
        ? `<input id="linked-file" type="file" accept=".sub" hidden>
          <button class="outline" id="linked-browse">${icon('upload', 17)}选择 .sub 文件</button>`
        : actionBtn('import', 'upload', '导入文件', '导入蓝图、战役存档或组合', 'outline') +
          actionBtn('new', 'file-plus-2', '新建蓝图', '新建蓝图', 'outline')) +
      `<button type="button" class="solid" id="lib-open" disabled>${icon('folder-open', 17)}${replacing ? '预览替换' : '打开蓝图'}</button>`,
    'wide library'
  )
  m.querySelector('#lib-search').focus()
  const grid = $('#library-grid')
  const sourceFilter = $('#lib-source')
  const extracted = sourceFilter.querySelector('option[value="extracted"]')
  extracted.hidden = true
  const cache = new Map(),
    queue = new Set()
  const preview = m.querySelector('#library-preview')
  const open = m.querySelector('#lib-open')
  let matches = [],
    active,
    hoverTimer
  const layout = m.querySelector('#lib-layout')
  const layoutKey = 'substudio.libraryGrid'
  let compact = localStorage.getItem(layoutKey) === 'true'
  function layoutChanged() {
    m.classList.toggle('library-compact', compact)
    layout.setAttribute('aria-pressed', String(compact))
    layout.title = compact ? '切换到列表与预览' : '切换到缩略图网格'
    layout.innerHTML = icon(compact ? 'panel-right' : 'grid-2x2')
    if (active) {
      const row = active
      active = null
      selectEntry(row)
      row.scrollIntoView({ block: 'nearest' })
    }
  }
  layout.onclick = () => {
    compact = !compact
    localStorage.setItem(layoutKey, String(compact))
    layoutChanged()
  }
  layoutChanged()
  async function renderBlueprint(key, node) {
    const { png } = await call('snapshot', {
      key,
      mode: 'thumbnail',
      width: 1056,
      height: 488,
      transparent: true,
      pad: 0.06,
      rulers: false,
    })
    if (!node.isConnected) return
    if (cache.size >= 32) cache.delete(cache.keys().next().value)
    cache.set(key, 'data:image/png;base64,' + png)
  }
  function showImage(key, src) {
    if (preview.dataset.key !== key || !preview.isConnected) return
    const img = new Image()
    img.alt = '蓝图预览'
    img.src = src
    preview.querySelector('.lib-stage').replaceChildren(img)
  }
  function selectEntry(row) {
    clearTimeout(hoverTimer)
    if (active === row) return
    active?.removeAttribute('aria-current')
    open.disabled = !row
    active = row
    preview.hidden = compact || !row
    if (!row) {
      preview.replaceChildren()
      delete preview.dataset.key
      delete open.dataset.key
      return
    }
    row.setAttribute('aria-current', 'true')
    open.dataset.key = row.dataset.key
    if (compact) {
      preview.replaceChildren()
      delete preview.dataset.key
      return
    }
    const index = +row.dataset.index
    const entry = matches[index]
    const { key, kind, display, file, source, submarineClass, tier, dimensions } = entry
    const [w, h] = dimensions.split(',').map(Number)
    const details = [
      [
        '类型',
        [types[kind] || kind, classes[submarineClass], kind === 'Player' && tier && 'T' + tier]
          .filter(Boolean)
          .join(' / '),
      ],
      ['来源', source === 'mod' || source === 'local' ? entry.package || origin[source] : origin[source]],
      ['尺寸', w > 0 && h > 0 ? w + ' × ' + h + ' px' : ''],
      ['文件', file],
    ]
    preview.dataset.key = key
    preview.innerHTML = `<div class="lib-heading"><strong>${esc(display)}</strong><b aria-hidden="true">${String(index + 1).padStart(2, '0')}</b></div>
      <div class="lib-stage scan-window">${icon(icons[kind] || 'ship', 42)}</div>
      <dl>${details
        .filter(([, value]) => value)
        .map(([label, value]) => `<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`)
        .join('')}</dl>`
    const stage = preview.querySelector('.lib-stage')
    if (cache.has(key)) showImage(key, cache.get(key))
    else if (entry.preview) {
      renderBlueprint(key, stage)
        .then(() => {
          if (stage.isConnected) showImage(key, cache.get(key))
        })
        .catch((error) => {
          if (!stage.isConnected) return
          const fallback = row.querySelector('img')
          if (fallback?.naturalWidth) {
            showImage(key, fallback.src)
            stage.title = error.message
            const notice = document.createElement('span')
            notice.className = 'file-preview-note'
            notice.textContent = '文件自带预览'
            stage.append(notice)
          } else {
            stage.title = error.message
            stage.textContent = '无法显示蓝图预览'
          }
        })
    } else if (row.querySelector('.lib-img [title]')) stage.textContent = '无法显示预览'
  }
  function inspectEntry(event) {
    const row = event.target.closest('.library-entry')
    if (!row) return
    if (event.type === 'focusin' || compact) return selectEntry(row)
    if (row.contains(event.relatedTarget)) return
    clearTimeout(hoverTimer)
    hoverTimer = setTimeout(() => {
      if (row.isConnected && row.matches(':hover')) selectEntry(row)
    }, 90)
  }
  grid.addEventListener(
    'error',
    (event) => {
      const cell = event.target.closest('.lib-img')
      if (cell) {
        cell.title = '文件缩略图不可用'
        cell.innerHTML = icon('triangle-alert')
      }
    },
    true
  )
  grid.addEventListener('pointerover', inspectEntry)
  grid.addEventListener('focusin', inspectEntry)
  let running = 0
  async function thumbnails() {
    if (running === 2 || !grid.isConnected || !queue.size) return
    running++
    try {
      while (grid.isConnected && queue.size) {
        const node = queue.values().next().value
        queue.delete(node)
        if (!node.isConnected) continue
        try {
          const key = node.dataset.thumb
          if (!cache.has(key)) await renderBlueprint(key, node)
          if (!node.isConnected) continue
          const img = new Image()
          img.alt = ''
          img.src = cache.get(key)
          node.replaceWith(img)
          showImage(key, img.src)
        } catch (err) {
          if (node.dataset.thumb === preview.dataset.key)
            preview.querySelector('.lib-stage').textContent = '无法显示预览'
          node.title = err.message
          node.innerHTML = icon('triangle-alert')
        }
      }
    } finally {
      running--
    }
  }
  const visible = new IntersectionObserver(
    (items) => {
      for (const { target, isIntersecting } of items) {
        if (isIntersecting) queue.add(target)
        else queue.delete(target)
      }
      thumbnails()
      thumbnails()
    },
    { root: grid }
  )
  m.addEventListener(
    'close',
    () => {
      clearTimeout(hoverTimer)
      visible.disconnect()
      queue.clear()
    },
    { once: true }
  )
  let all = []
  function paint() {
    visible.disconnect()
    queue.clear()
    const kind = $('#lib-kind').value,
      source = sourceFilter.value,
      q = $('#lib-search').value.trim().toLowerCase().split(/\s+/)
    matches = all.filter(
      (i) =>
        (!kind || kind === i.kind) &&
        (!source || source === i.source) &&
        q.every((word) => [i.name, i.display, i.file, i.package].join(' ').toLowerCase().includes(word))
    )
    $('#lib-count').textContent = '共 ' + num(matches.length) + ' 份蓝图'
    grid.innerHTML =
      matches
        .map(
          (
            i,
            index
          ) => `<button class="library-entry" data-index="${index}" data-key="${i.key}" title="${esc(i.file + ' / ' + (i.package || origin[i.source]))}">
            <span class="lib-img">${i.preview ? `<img alt="" src="/preview/${i.key}" loading="lazy">` : `<span data-thumb="${i.key}">${icon(icons[i.kind] || 'ship', 24)}</span>`}</span>
            <span class="lib-name"><strong>${esc(i.display)}</strong><span class="tiny">${esc(i.source === 'mod' || i.source === 'local' ? i.package : origin[i.source])} · ${esc(i.file)}</span></span>
            <span class="lib-type">${esc(types[i.kind] || i.kind)}</span>
          </button>`
        )
        .join('') || empty('没有符合条件的蓝图')
    selectEntry(grid.querySelector('.library-entry'))
    grid.scrollTop = 0
    grid.querySelectorAll('[data-thumb]').forEach((node) => visible.observe(node))
  }
  const load = async (refresh) => {
    const data = await call('library', { refresh, limit: 2000 })
    if (!grid.isConnected) return
    all = replacing ? data.items.filter((row) => Object.hasOwn(kinds, row.kind)) : data.items
    if (refresh) cache.clear()
    extracted.hidden = !all.some((item) => item.source === 'extracted')
    if (extracted.hidden && extracted.selected) sourceFilter.value = ''
    const rank = (i) =>
      ({ project: 0, local: 1, extracted: 2, vanilla: 3, mod: 4 })[i.source] * 20 +
      Object.keys(types).indexOf(i.kind)
    all.sort(
      (a, b) =>
        rank(a) - rank(b) || (a.source === 'project' ? b.modified - a.modified : a.name.localeCompare(b.name))
    )
    paint()
  }
  async function choose(source) {
    if (!replacing) return openDoc('open', source)
    if (grid.inert) return
    grid.inert = open.disabled = true
    try {
      await reviewLinked({ ...target, ...source }, grid)
    } finally {
      grid.inert = false
      open.disabled = !active
    }
  }
  if (replacing) {
    const input = $('#linked-file')
    async function fromFile(file) {
      if (!file || !/\.sub$/i.test(file.name)) throw Error('请选择一份 .sub 蓝图')
      const data = await fileData(file)
      if (m.open && input.isConnected) await choose({ data })
    }
    $('#linked-browse').onclick = () => input.click()
    input.onchange = () => {
      const file = input.files[0]
      input.value = ''
      if (file) app.run(() => fromFile(file))
    }
    m.ondrop = (ev) => {
      ev.preventDefault()
      ev.stopPropagation()
      if (!input.isConnected) return
      const files = ev.dataTransfer.files
      app.run(() => fromFile(files.length === 1 && files[0]))
    }
    m.addEventListener('close', () => { m.ondrop = null }, { once: true })
  }
  grid.onclick = open.onclick = (ev) => {
    const key = ev.target.closest('button')?.dataset.key
    if (key) app.run(() => choose({ key }))
  }
  $('#lib-search').oninput = paint
  $('#lib-search').onkeydown = (ev) => {
    if (ev.isComposing) return
    if (ev.key === 'Enter' && matches.length === 1) {
      ev.preventDefault()
      open.click()
    } else if (ev.key === 'ArrowDown' && grid.querySelector('.library-entry')) {
      ev.preventDefault()
      grid.querySelector('.library-entry').focus()
    }
  }
  grid.onkeydown = (ev) => {
    const row = ev.target.closest('.library-entry')
    if (!row) return
    const columns = compact ? getComputedStyle(grid).gridTemplateColumns.split(' ').length : 1
    let step
    if (ev.key === 'ArrowUp') step = -columns
    else if (ev.key === 'ArrowDown') step = columns
    else if (compact && ev.key === 'ArrowLeft') step = -1
    else if (compact && ev.key === 'ArrowRight') step = 1
    else return
    ev.preventDefault()
    const index = +row.dataset.index + step
    if (index < 0) $('#lib-search').focus()
    else grid.children[index]?.focus()
  }
  $('#lib-kind').onchange = paint
  sourceFilter.onchange = paint
  on('[data-action=refresh-library]', () => load(true))
  await load(false)
}
const blueprints = {
  Player:
    'M10 21h12l8-6h42l8 5h4q8 0 9 6-1 8-15 9H29l-13-7h-6zM40 15l4-9h14l4 9M49 6V2h5M10 17v15M6 20v9M26 25h43M75 25h4',
  Shuttle: 'M15 21h12l7-6h25l10 4 10 10-8 5H28l-13-5zM30 24h18M55 24h13M15 18v14M44 15v-5h10v5',
  Outpost:
    'M11 16h27V9h21v7h26v13H59v6H38v-6H11zM19 16V8h8v8M23 8V3M45 9V3h8v6M67 16v-5h9v5M39 16v13M58 16v13M19 22h7M70 22h7M46 20h4v5h-4zM25 29v5M71 29v5',
  OutpostModule:
    'M19 15h10v-5h38v5h10v14H67v5H29v-5H19zM29 10v24M67 10v24M37 17h22v10H37zM45 17v10M19 20h-5M77 20h5',
  BeaconStation:
    'M25 32h46l7 5H18zM32 32V19h32v13M39 19l4-6h10l4 6M48 13V7M46 5h4v3h-4zM40 3q-4 4 0 8M56 3q4 4 0 8M36 24h7M53 24h7',
  Wreck:
    'M10 21l14-3 8-6 21-3-4 7 5 5-7 8-18 2-12-4-6 1zM38 11l1-6 8-2 4 6M60 15l18 3q10 3 10 11l-11 3-21-3 4-6-4-4zM23 24l17-3M67 23l8 1M10 17l2 14M49 35l4-1',
}
function blueprintIcon(kind) {
  const drawing =
    kind === 'AIControlled'
      ? `<path d="${blueprints.Player}" transform="translate(8.4 -3.5) scale(.8)" stroke-width="1.9"/>
       <path d="M38 41l4.5-11h1L48 41M40 37h6M52 30h6M55 30v11M52 41h6" stroke-width="2"/>`
      : `<path d="${blueprints[kind]}"/>`
  return `<svg aria-hidden="true" class="type-silhouette" viewBox="0 0 96 42">${drawing}</svg>`
}
export function create() {
  dialog(
    '新建蓝图',
    `<label class="field">蓝图名称<input id="new-name" maxlength="30" value="未命名潜艇" autofocus></label>
  <fieldset class="type-grid"><legend>蓝图类型</legend>${Object.entries(types)
    .filter(([k]) => k !== 'Ruin')
    .map(
      ([k, v]) =>
        `<button data-kind="${k}" aria-pressed="${k === 'Player'}" class="${k === 'Player' ? 'active' : ''}">
          ${blueprintIcon(k)}
          <span>${v}</span>${icon('check', 14)}</button>`
    )
    .join('')}</fieldset>`,
    cancel + ok('创建蓝图', 'plus'),
    'medium new-blueprint'
  )
  const input = $('#new-name')
  input.select()
  $$('.type-grid button').forEach(
    (el) =>
      (el.onclick = () => {
        $$('.type-grid button').forEach((b) => {
          b.classList.toggle('active', b === el)
          b.setAttribute('aria-pressed', String(b === el))
        })
        if (input.value.startsWith('未命名')) input.value = '未命名' + types[el.dataset.kind]
      })
  )
  on('#confirm', () => openDoc('new', { kind: $('.type-grid .active').dataset.kind, name: input.value.trim() }))
}
const metaKeys = {
  name: '蓝图名称',
  type: '类型',
  description: '描述',
  price: '售价',
  tier: '级别',
  class: '类别',
  tags: '标签',
  recommendedcrewsizemin: '最少船员',
  recommendedcrewsizemax: '最多船员',
  recommendedcrewexperience: '经验要求',
  requiredcontentpackages: '所需内容包',
  initialsuppliesspawned: '已生成初始物资',
  ismanuallyoutfitted: '手动配备物资',
  cargocapacity: '货物容量',
  outposttags: '前哨站标签',
  flags: '模块标记',
  allowattachto: '允许连接',
  allowedlocationtypes: '地点类型',
  MaxCount: '数量上限',
  Commonness: '生成权重',
  GapPositions: '连接方向',
  Placement: '放置位置',
  MinLevelDifficulty: '最低难度',
  MaxLevelDifficulty: '最高难度',
  Reward: '报酬',
  MissionTags: '任务标签',
}
export function properties() {
  const meta = app.scene.meta
  const integers = app.catalog.metadataIntegers
  function validate(input) {
    const key = input.dataset.meta
    if (!Object.hasOwn(integers, key.toLowerCase()) || input.value === meta[key]) return
    const [label, min, max] = integers[key.toLowerCase()]
    const text = input.value.trim()
    if (/^[+-]?[0-9]+$/.test(text) && Number(text) >= min && Number(text) <= max) return
    input.value = meta[key]
    requestAnimationFrame(() => input.scrollIntoView({ block: 'center' }))
    throw Error(`${label}需要 ${min} 至 ${max} 之间的整数`)
  }
  function entry(k) {
    const v = meta[k] || '',
      attr = 'data-meta="' + esc(k) + '"'
    const values =
      k === 'class'
        ? classes
        : k === 'type'
          ? Object.fromEntries(Object.entries(types).filter(([k]) => k !== 'Shuttle'))
          : k === 'tier'
            ? { 1: 'I', 2: 'II', 3: 'III' }
            : k === 'recommendedcrewexperience'
              ? {
                  CrewExperienceLow: '初级',
                  CrewExperienceMid: '中级',
                  CrewExperienceHigh: '高级',
                  Unknown: '未知',
                }
              : null
    const el =
      k === 'description' || k === 'requiredcontentpackages'
        ? `<textarea ${attr} rows="${k === 'description' ? 4 : 2}">${esc(v)}</textarea>`
        : values
          ? `<select ${attr}>${pickOptions(values, v)}</select>`
          : `<input ${attr} value="${esc(v)}" ${k === 'name' ? 'maxlength="30"' : Object.hasOwn(integers, k.toLowerCase()) ? 'inputmode="numeric" required' : ''}>`
    const label = metaKeys[k] || propertyName(k, 'Submarine')
    return `<label class="field" ${helpFor(k, 'Submarine')}><span>${esc(label)}</span>${el}</label>`
  }
  const first = [
    'name',
    'type',
    'class',
    'tier',
    'price',
    'tags',
    'recommendedcrewsizemin',
    'recommendedcrewsizemax',
  ]
  const omit = new Set([
    ...first,
    'previewimage',
    'description',
    'checkval',
    'dimensions',
    'gameversion',
    'requiredcontentpackages',
    'linkedto',
    'pos',
    'filepath',
    'originallinkedto',
    'originalmyport',
  ])
  const others = Object.keys(meta).filter((k) => !omit.has(k))
  dialog(
    '蓝图属性',
    `<div class="meta-grid">${first
      .filter((k) => k in meta)
      .map(entry)
      .join('')}</div>
    ${entry('description')}${entry('requiredcontentpackages')}
    <details><summary>其他属性 · ${others.length}</summary><div class="meta-grid">${others.map(entry).join('')}</div></details>`,
    cancel + ok('应用修改'),
    'medium'
  )
  const fields = $$('[data-meta]')
  for (const input of fields) {
    if (!input.required) continue
    input.onblur = (ev) => {
      if (ev.relatedTarget !== $('#confirm') && $('#modal').open) app.run(() => validate(input))
    }
  }
  on('#confirm', async () => {
    const attrs = {}
    for (const input of fields) {
      const key = input.dataset.meta
      if (input.value === (meta[key] || '')) continue
      validate(input)
      attrs[key] = input.value
    }
    if (Object.keys(attrs).length) await app.edit([{ op: 'meta', attrs }], '修改蓝图属性')
    close()
  })
}
async function persist(mode, name, settings = {}) {
  const owner = $('#modal[open] .dialog-actions')
  const scene = app.scene,
    params = { ...guard(scene), name, ...settings }
  const linked = settings.scope >= 0
  if (['Player', 'Shuttle'].includes(linked ? scene.kind : scene.mainKind)) {
    const image = await call('snapshot', {
      ...guard(scene),
      ...(linked ? { scope: settings.scope } : { main: true }),
      width: 640,
      height: 360,
      mode: 'clean',
      transparent: true,
      pad: 0.035,
    })
    params.preview = image.png
  }
  if (owner && (!owner.isConnected || !$('#modal').open)) return
  if (mode === 'publish') params.review = true
  const response = await call(mode === 'pack' ? 'export' : mode, { ...params, pack: mode === 'pack' })
  if (response.replacement) {
    if (!owner?.isConnected) return
    const { name, path, files, removed, backup } = response.replacement
    const list = (items, verb) => items.map((file) =>
      `<li><strong>${verb}</strong><span>${esc(file)}</span></li>`
    ).join('')
    dialog(
      '替换「' + name + '」',
      `<p class="save-target">${icon('folder-open', 16)}${esc(path)}</p>
       <ul class="replace-files">${list(files, '写入')}${list(removed, '移除')}</ul>
       <p class="save-target">备份至 ${esc(backup)}</p>`,
      cancel + ok('备份并替换', 'save')
    )
    $('#modal .dialog-actions [data-action=close]').focus()
    on('#confirm', async () => {
      const confirmation = $('#confirm')
      const result = await call('publish', { ...params, confirmation: response.confirmation })
      await app.refresh()
      if (confirmation.isConnected) close()
      published(result, settings)
    })
    return
  }
  if (mode === 'pack' || mode === 'export') {
    const file = name + (mode === 'pack' ? '.zip' : '.sub')
    download(response, file)
    if (!window.chrome?.webview) toast('已生成 ' + file, false, 'download')
  } else {
    await app.refresh()
    if (mode === 'publish') published(response, settings)
    else {
      toast(`项目已保存 · ${response.path}`)
      const notice = $('#toast')
      notice.insertAdjacentHTML('beforeend', '<button id="publish-saved">导出至本地 Mod</button>')
      on('#publish-saved', () => {
        notice.hidden = true
        if (response.session !== app.scene.session || response.revision !== app.scene.revision)
          throw Error('蓝图已变化，请重新保存后导出。')
        return save('publish', { linked, saved: { path: response.path, name, settings } })
      })
    }
  }
  if (owner?.isConnected) close()
  return true
}
function published(response, settings) {
  if (response.unchanged) return toast('本地 Mod 已是最新版本')
  const enable = settings.harbor?.enabled ? ' · 启用时排在 Home & Harbor 上方' : ''
  const verb = response.backup ? '已备份并替换' : '已导出'
  toast(`${verb} · ${response.path}${enable}`)
}
export function askClose(name) {
  const d = $('#close-document')
  $('#close-name').textContent = '要保存对「' + name + '」的修改吗？'
  return new Promise((resolve) => {
    d.oncancel = () => resolve('cancel')
    d.onsubmit = (ev) => {
      ev.preventDefault()
      d.close()
      resolve(ev.submitter?.value || 'cancel')
    }
    d.showModal()
  })
}
export async function save(mode, { saveAs = false, afterSave, saved, linked = false } = {}) {
  const s = app.scene
  if (mode === 'save' && !saveAs && !linked && s.project && s.project === s.mainName) {
    app.saving = persist('save', s.mainName)
    try {
      await app.saving
    } finally {
      app.saving = null
    }
    return afterSave?.()
  }
  const source = linked ? { scope: s.scope } : {}
  const chooseFormat = linked && mode === 'export'
  const formats = { export: '.sub 文件', pack: 'Mod 压缩包', publish: '本地 Mod' }
  if (chooseFormat && s.scopeTextures) {
    delete formats.export
    mode = 'pack'
  }
  const titles = { pack: '导出 Mod 压缩包', publish: '导出至本地 Mod', export: '导出 .sub 文件', save: '保存项目' }
  let title = titles[mode]
  if (linked) title = chooseFormat ? '单独导出关联艇' : mode === 'save' ? '关联艇另存为项目' : '导出关联艇至本地 Mod'
  else if (s.scope >= 0) title += ' · 整艇'
  const destination = () => mode === 'publish' ? 'Barotrauma / LocalMods'
    : mode === 'save' ? 'SubStudio / Projects'
    : window.chrome?.webview ? '' : '浏览器下载'
  const kind = linked ? s.kind : s.mainKind
  const configurable = ['Player', 'Shuttle'].includes(kind) || (kind === 'OutpostModule' && mode !== 'export')
  const info = configurable ? await call('save_options', { ...guard(s), ...source }) : null
  const copy = info?.harbor?.enabled && info.nameInUse && !s.canUpdate && !s.project
  const name = saved?.name ?? (linked ? s.meta.name : copy ? s.mainName.slice(0, 28) + ' 改' : s.mainName)
  const publish = info?.harbor && mode === 'save' && !afterSave
  const initial = linked && saved ? { ...info, ship: { ...info.ship, ...saved.settings.ship },
    description: saved.settings.description ?? info.description } : info
  const modal = dialog(
    title,
    `${chooseFormat ? `<div class="tabs" id="linked-formats">${Object.entries(formats).map(([key, label]) =>
      `<button type="button" data-format="${key}">${label}</button>`).join('')}</div>` : ''}
    <label class="field">${mode === 'publish' ? '内容包与蓝图名称' : '蓝图名称'}<input autofocus id="save-name" maxlength="30" value="${esc(name)}"></label>
    <p class="save-target" id="save-destination" ${destination() ? '' : 'hidden'}>${icon('folder-open', 16)}<span>${destination()}</span></p>
    ${saved ? `<p class="save-target">来自 ${esc(saved.path)}</p>` : ''}
    ${saveFields(initial)}
    ${(linked || s.scope < 0) && s.issues.length ? '<p class="notice">检查提示 · ' + s.issues.length + ' 项</p>' : ''}`,
    (publish ? `<button class="outline" id="save-publish">${icon('package')}导出本地 Mod</button>` : '') +
      cancel + (mode === 'save' ? ok('保存', 'save') : ok('导出', 'download')),
    info ? 'save-options' : ''
  )
  const read = info ? initSaveFields(modal, info, app.catalog) : () => ({})
  if (chooseFormat) {
    const tabs = $$('#linked-formats button')
    const target = $('#save-destination')
    function choose(key) {
      mode = key
      for (const tab of tabs) {
        const active = tab.dataset.format === mode
        tab.classList.toggle('active', active)
        tab.setAttribute('aria-pressed', String(active))
      }
      target.hidden = !destination()
      target.querySelector('span').textContent = destination()
    }
    for (const tab of tabs) tab.onclick = () => choose(tab.dataset.format)
    choose(mode)
  }
  const input = $('#save-name')
  input.select()
  async function submit(destination) {
    if (!input.value.trim()) throw Error('请填写蓝图名称')
    if (s.document !== app.scene.document || s.session !== app.scene.session || s.revision !== app.scene.revision)
      throw Error('蓝图已变化，请重新打开保存窗口。')
    if (await persist(destination, input.value.trim(), { ...source, ...read() })) await afterSave?.()
  }
  on('#confirm', () => submit(mode))
  if (publish) on('#save-publish', () => submit('publish'))
}
export function screenshot() {
  const ids = app.getIds()
  const m = dialog(
    '导出蓝图图像',
    `<div id="shot-preview" class="scan-window"></div>
    <div class="meta-grid"><label class="field">视图<select id="shot-mode">${pickOptions(Object.fromEntries(Object.entries(modes).filter(([k]) => k !== 'agent')), ['agent', 'design'].includes(app.view.mode) ? 'clean' : app.view.mode)}</select></label>
  <label class="field">宽度<select id="shot-width">${pickOptions({ 1280: '1,280 px', 1920: '1,920 px', 2560: '2,560 px', 3840: '3,840 px' }, 1920)}</select></label></div>
  <label class="field">取景范围<select id="shot-area"><option value="full">整份蓝图</option><option value="view">当前画面</option>${ids.length ? '<option value="ids">聚焦所选对象</option>' : ''}</select></label>
  <div class="shot-toggles">
    <label class="row"><input type="checkbox" id="shot-lighting" ${app.view.lighting ? 'checked' : ''}>灯光预览</label>
    <label class="row"><input type="checkbox" id="alpha" checked>透明背景（纯净预览）</label>
  </div>`,
    '<output id="shot-size"></output>' + cancel + ok('导出 PNG', 'image-down'),
    'medium shot-dialog'
  )
  const stage = m.querySelector('#shot-preview')
  const alpha = m.querySelector('#alpha')
  const area = m.querySelector('#shot-area')
  const width = m.querySelector('#shot-width')
  const mode = m.querySelector('#shot-mode')
  const light = m.querySelector('#shot-lighting')
  const size = m.querySelector('#shot-size')
  const confirm = m.querySelector('#confirm')
  let pending, rendered
  async function preview() {
    alpha.disabled = mode.value !== 'clean'
    stage.setAttribute('aria-busy', 'true')
    confirm.disabled = true
    size.textContent = '正在生成预览…'
    const aspect = area.value === 'view' ? app.view.w / app.view.h : 16 / 9
    const opts = {
      mode: mode.value,
      width: +width.value,
      height: Math.round(+width.value / aspect),
      lighting: light.checked,
      lightTime: app.view.lightTime,
      transparent: mode.value === 'clean' && alpha.checked,
      rect: area.value === 'view' ? app.view.rect : null,
      ids: area.value === 'ids' ? ids : [],
    }
    const request = call('snapshot', { ...guard(app.scene), ...opts })
    pending = request
    try {
      const shot = await request
      if (!stage.isConnected || pending !== request) return
      rendered = { png: shot.png, name: app.scene.meta.name + '-' + opts.mode + '.png' }
      size.textContent = shot.width + ' × ' + shot.height + ' px'
      const image = new Image()
      image.alt = '导出图像预览'
      image.src = 'data:image/png;base64,' + shot.png
      stage.replaceChildren(image)
      confirm.disabled = false
    } catch (err) {
      if (!stage.isConnected || pending !== request) return
      size.textContent = '无法生成预览'
      stage.replaceChildren()
      throw err
    } finally {
      if (pending === request) stage.removeAttribute('aria-busy')
    }
  }
  stage.parentElement.addEventListener('change', () => app.run(preview))
  app.run(preview)
  on('#confirm', () => {
    download(blobFrom64(rendered.png), rendered.name)
    close()
  })
}

export function packages() {
  return modLoader(app)
}
export function stow(id, index, slot) {
  const e = app.view.byId[id],
    c = e.containers[index]
  const rule = slotRule(c, slot)
  const label = slotLabel(rule, app.catalog.prefabs)
  const stack = c.slots[slot]
  const key = app.view.byId[stack.at(-1)]?.key
  dialog(
    '放入物品 · 槽位 ' + (slot + 1) + (label ? ' · ' + label : ''),
    `<div class="stow-filters">${searchBox('stow-search', '物品名称、标识符或编号')}
    <select id="stow-kind" aria-label="放入来源"><option value="new">部件库</option><option value="existing">蓝图中的物品</option></select></div>
    <div id="stow-list" class="scroll"></div>`,
    cancel,
    'medium'
  )
  function update() {
    const isNew = $('#stow-kind').value === 'new'
    const q = $('#stow-search').value.trim().toLowerCase()
    const items = (isNew ? Object.values(app.catalog.prefabs) : app.scene.entities).filter(
      (i) =>
        i.kind === 'Item' &&
        i.id !== id &&
        !stack.includes(i.id) &&
        !i.wire &&
        (!key || i.key === key) &&
        (!isNew || (i.width && i.height)) &&
        slotAccepts(rule, app.catalog.prefabs[i.key], i) &&
        [i.name, i.sourceName, i.identifier, '#' + i.id].join(' ').toLowerCase().includes(q)
    )
    if (q) {
      const exact = (i) => [i.identifier, i.name, '#' + i.id].some((value) => value?.toLowerCase() === q)
      items.sort((a, b) => Number(exact(b)) - Number(exact(a)))
    }
    $('#stow-list').innerHTML =
      items
        .slice(0, 150)
        .map(
          (i) =>
            `<button class="obj-row" data-stow-id="${esc(isNew ? i.identifier : i.id)}"><canvas data-pic="${esc(i.key)}"></canvas><span>${esc(i.name)}<small>${esc(i.identifier)}</small></span>${isNew ? icon('plus', 15) : '<code>#' + i.id + '</code>'}</button>`
        )
        .join('') || empty('没有符合该槽位要求的物品')
    $('#stow-list').scrollTop = 0
    app.requestIcons()
  }
  update()
  $('#stow-list').onscroll = app.requestIcons
  $('#stow-search').oninput = update
  $('#stow-search').onkeydown = (ev) => {
    if (ev.key !== 'Enter' || ev.isComposing) return
    const candidates = $$('#stow-list [data-stow-id]')
    if (candidates.length === 1) {
      ev.preventDefault()
      candidates[0].click()
    }
  }
  $('#stow-kind').onchange = update
  $('#stow-search').focus()
  $('#stow-list').onclick = (ev) =>
    app.run(async () => {
      const ref = ev.target.closest('button')?.dataset.stowId
      if (!ref) return
      const add = $('#stow-kind').value === 'new'
      await requestStore(app, e, index, slot, add ? { key: ref } : { id: +ref })
    })
}
export function batch() {
  const ids = app.getIds()
  const kinds = new Set(ids.map((id) => app.view.byId[id].kind))
  const kind = kinds.size === 1 ? app.view.byId[ids[0]].kind : ''
  dialog(
    '批量修改 · ' + ids.length + ' 个对象',
    `<label class="field">属性名<input id="attr-name" placeholder="Layer" value="Layer" list="attrs"></label>
    <datalist id="attrs">${['Layer', 'HiddenInGame', 'SpriteColor', 'Scale', 'Rotation', 'SpriteDepth', 'NonInteractable'].map((k) => '<option>' + k + '</option>').join('')}</datalist>
    <label class="field" ${helpFor('Layer', kind)}>新值<input id="attr-value" placeholder="图层名称"></label>`,
    cancel + ok('应用属性')
  )
  $('#attr-name').oninput = (ev) => {
    const key = ev.target.value.trim()
    const input = $('#attr-value')
    const label = propertyName(key, kind)
    input.placeholder = label
    input.parentElement.dataset.helpKey = key
  }
  on('#confirm', async () => {
    const key = $('#attr-name').value.trim(),
      value = $('#attr-value').value
    if (!key) throw Error('请填写属性名')
    await app.edit(
      ids.map((id) => ({ op: 'set', id, attrs: { [key]: value } })),
      '批量修改 ' + key
    )
    close()
  })
}
export async function xml() {
  const id = app.getIds()[0]
  const {
    items: [item],
  } = await call('inspect', { id, xml: true })
  dialog('对象 XML · #' + id, '<pre>' + esc(item.xml) + '</pre>', cancel + ok('复制 XML', 'copy'), 'medium')
  on('#confirm', async () => {
    await copyText(item.xml)
    close()
  })
}
export function route() {
  const e = app.view.byId[app.getIds()[0]]
  dialog(
    '线路节点 · #' + e.id,
    `<label class="field">每行一个 X, Y 坐标，包含两端<textarea id="nodes" class="mono" rows="10">${esc(e.nodes.map((i) => i.join(', ')).join('\n'))}</textarea></label>`,
    cancel + ok('更新线路')
  )
  on('#confirm', async () => {
    const nodes = $('#nodes')
      .value.trim()
      .split(/\r?\n/)
      .map((r) => r.split(',').map(Number))
    await app.edit([{ op: 'route', id: e.id, nodes }], '更新线路')
    close()
  })
}
export async function remove() {
  const ids = app.getIds()
  if (!ids.length) return
  const ops = [{ op: 'remove', ids, cascade: true }]
  const preview = await call('edit', { ...guard(app.scene), operations: ops, dryRun: true })
  const extra = preview.result.deleted.filter((i) => !ids.includes(i))
  if (extra.length) {
    const titles = extra
      .slice(0, 10)
      .map((i) => '#' + i + ' ' + (app.view.byId[i]?.name || ''))
      .join('、')
    confirmAction(
      `同时删除这 ${extra.length} 个关联对象？`,
      titles + (extra.length > 10 ? ' 等' : ''),
      '一并删除',
      () => app.edit(ops, '删除对象及关联内容', { select: [] })
    )
  } else await app.edit(ops, '删除对象', { select: [] })
}
export { help } from './navigation.js'
