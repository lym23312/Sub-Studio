import { clamp } from './math.js'

export const $ = (selector) => document.querySelector(selector)
export const $$ = (selector) => [...document.querySelectorAll(selector)]
export const esc = (str) =>
  String(str ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]
  )
export const icon = (name, size = 18) =>
  `<svg class="icon" width="${size}" height="${size}" aria-hidden="true"><use href="/icons.svg#${name}"/></svg>`

export function groupedIssues(items, unimportant, generate) {
  const render = (row, index, marked = false) => {
    const check = `<button class="check-row ${row.severity}" data-${marked ? 'unimportant' : 'check'}="${index}">${icon(marked ? 'eye-off' : 'triangle-alert', 17)}<span>${esc(row.text)}</span></button>`
    if (!generate || marked || !['missing-hull', 'no-hull'].includes(row.code)) return check
    if (!row.rect && row.code !== 'no-hull') return check
    const label = row.rect ? '预览此处的舱室' : '生成舱室'
    return `<div class="layout-check">${check}<button data-layout-hull="${index}" title="${label}" aria-label="${label}">${icon('generate', 17)}</button></div>`
  }
  const fold = (code, title, rows) =>
    `<details data-findings="${code}"><summary>${title}<span>${rows.length} 项</span></summary>${rows.join('')}</details>`
  const titles = {
    'missing-hull': '缺少舱室范围',
    overlap: '舱室重叠',
    prefab: '缺少部件',
  }
  const groups = new Map()
  items.forEach((row, index) => {
    if (titles[row.code] && row.severity !== 'error') {
      if (!groups.has(row.code)) groups.set(row.code, [])
      groups.get(row.code).push(index)
    }
  })
  const parts = []
  items.forEach((row, index) => {
    const group = groups.get(row.code)
    if (row.severity === 'error' || !group || group.length < 4) parts.push(render(row, index))
    else if (group[0] === index) {
      parts.push(fold(row.code, titles[row.code], group.map((i) => render(items[i], i))))
    }
  })
  if (unimportant.length)
    parts.push(fold('unimportant', '不重要', unimportant.map((row, i) => render(row, i, true))))
  return parts.join('')
}
export const types = {
  Player: '潜艇',
  Shuttle: '穿梭艇',
  Outpost: '前哨站',
  OutpostModule: '站点模块',
  BeaconStation: '信标站',
  Wreck: '沉船',
  AIControlled: 'AI 潜艇',
  Ruin: '遗迹',
}
export const classes = { Scout: '侦察型', Attack: '攻击型', Transport: '运输型', Undefined: '未分类' }
export const kinds = {
  Item: '物品',
  Structure: '结构',
  Wire: '电线',
  Hull: '舱室',
  Gap: '间隙',
  WayPoint: '路径点',
}
export const icons = {
  Item: 'box',
  Structure: 'layers-2',
  Wire: 'cable',
  Hull: 'square-dashed',
  Gap: 'square-split-horizontal',
  WayPoint: 'waypoints',
  Player: 'ship',
  Shuttle: 'navigation',
  Outpost: 'warehouse',
  OutpostModule: 'blocks',
  BeaconStation: 'radar',
  Wreck: 'anchor',
  AIControlled: 'cpu',
  Ruin: 'shell',
}
export const origin = {
  vanilla: '原版',
  mod: '已启用 Mod',
  local: '本地 Mod',
  project: '我的项目',
  extracted: '从战役存档提取的蓝图',
  import: '导入文件',
  new: '新建',
}
export const category = {
  Machine: '机械',
  Electrical: '电气',
  Structure: '结构',
  Decorative: '装饰',
  Weapon: '武器',
  Diving: '潜水',
  Medical: '医疗',
  Equipment: '装备',
  Fuel: '燃料',
  Material: '材料',
  Misc: '其他',
  Alien: '异星',
  Wrecked: '残骸',
  Legacy: '旧版',
  None: '未分类',
}
export const actionBtn = (a, i, label = '', title = label, cls = '') =>
  `<button data-action="${a}" class="${cls}" title="${esc(title)}" aria-label="${esc(title)}">${i ? icon(i) : ''}${esc(label)}</button>`
export const pickOptions = (dict, key) =>
  Object.entries(dict)
    .map(([val, txt]) => `<option value="${esc(val)}" ${val == key ? 'selected' : ''}>${esc(txt)}</option>`)
    .join('')
export const searchBox = (id, hint, value = '') =>
  `<label class="search">${icon('search', 16)}<input type="search" id="${id}" value="${esc(value)}" placeholder="${esc(hint)}" autocomplete="off" aria-label="${esc(hint)}"><kbd>/</kbd></label>`
export const section = (name, n = '') =>
  `<div class="section-title"><strong>${esc(name)}</strong><span>${esc(n)}</span></div>`
export const empty = (msg, glyph = 'search-x') =>
  `<div class="empty">${icon(glyph, 24)}<span>${esc(msg)}</span></div>`
export const num = (n) => Number(n).toLocaleString('en-US')
export const entityType = (e) => (e.wire ? 'Wire' : e.kind)
export const idRow = (e, detail = '', cls = '') =>
  `<button class="obj-row ${cls}" data-select="${e.id}" title="${esc(e.name + '  #' + e.id + '  ' + e.identifier)}">${icon(icons[entityType(e)] || 'box', 16)}<span>${esc(e.name)}${detail ? '<small>' + esc(detail) + '</small>' : ''}</span><code>#${e.id}</code></button>`
export function toast(message, bad = false, symbol = bad ? 'circle-alert' : 'circle-check') {
  const el = $('#toast')
  clearTimeout(el.timer)
  el.hidden = false
  el.classList.toggle('error', bad)
  el.innerHTML = icon(symbol, 18) + '<span>' + esc(message) + '</span>'
  el.timer = setTimeout(() => (el.hidden = true), bad || message.length > 32 ? 8000 : 2900)
}
export function dialog(title, content, actions = '', className = '') {
  const m = $('#modal')
  m.className = className
  m.innerHTML = `<div class="dialog-head"><strong id="modal-title">${esc(title)}</strong><i></i>${actionBtn('close', 'x', '', '关闭')}</div><div class="dialog-body scroll">${content}</div>${actions ? '<div class="dialog-actions">' + actions + '</div>' : ''}`
  m.setAttribute('aria-labelledby', 'modal-title')
  if (!m.open) m.showModal()
  return m
}
export const close = () => $('#modal').close()
export function popup(el, items, context = null) {
  const menu = $('#popup')
  if (!context && !menu.hidden && menu.owner === el) {
    menu.hidden = true
    return
  }
  menu.owner = el
  menu.command = context?.command
  menu.classList.toggle('context', !!context)
  menu.innerHTML =
    (context?.title ? `<strong class="truncate">${esc(context.title)}</strong>` : '') +
    items
      .map((i) => {
        if (!i) return '<hr>'
        if (typeof i === 'string') return `<strong class="truncate" title="${esc(i)}">${esc(i)}</strong>`
        return `<button data-menu="${esc(i[0])}" class="${i[4] ? 'active' : ''}">${icon(i[1], 16)}<span class="truncate">${esc(i[2])}</span><kbd>${esc(i[3] || '')}</kbd></button>`
      })
      .join('')
  menu.hidden = false
  menu.scrollTop = 0
  if (context) {
    const { x, y } = context
    menu.style.left = Math.max(4, x + menu.offsetWidth + 6 < innerWidth ? x : x - menu.offsetWidth) + 'px'
    menu.style.top = clamp(y, 4, innerHeight - menu.offsetHeight - 6) + 'px'
    return
  }
  const r = el.getBoundingClientRect()
  menu.style.left = clamp(r.left, 4, window.innerWidth - menu.offsetWidth - 8) + 'px'
  const top = r.bottom + menu.offsetHeight + 4 > innerHeight ? r.top - menu.offsetHeight - 5 : r.bottom + 5
  menu.style.top = Math.max(4, top) + 'px'
}
export function download(blob, name) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 30000)
}
export function blobFrom64(base) {
  return new Blob([Uint8Array.from(atob(base), (c) => c.charCodeAt(0))], { type: 'image/png' })
}
export async function copyText(str) {
  await navigator.clipboard.writeText(str)
  toast('已复制到剪贴板')
}
export function tipEvent(node, html) {
  const tip = $('#tip')
  if (!html) {
    tip.hidden = true
    return
  }
  tip.innerHTML = html
  tip.hidden = false
  const r = node.getBoundingClientRect()
  tip.style.left = r.right + 10 + 'px'
  tip.style.top = Math.min(r.top, innerHeight - tip.clientHeight - 24) + 'px'
}
