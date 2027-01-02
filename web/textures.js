import { $, $$, esc, icon, actionBtn, dialog, close, toast, searchBox } from './ui.js'
import { call, guard } from './client.js'
import { Art } from './art.js'
import { fileData } from './import-files.js'

export function imageDialog(app, { target, file, point } = {}) {
  const chosen = target || app.view.byId[app.getIds()[0]]
  const original = chosen && app.catalog.prefabs[chosen.key]
  const base = original?.skinBase ?? original?.key
  const canSkin = !!base && app.getIds().length === 1
  const m = dialog(
    '贴图与外观',
    `
    <div class="art-tabs">
      <button data-use="place" class="active" title="无碰撞装饰">${icon('image')}添加装饰</button>
      <button data-use="skin" ${canSkin ? '' : 'disabled'} title="${canSkin ? esc(chosen.name + ' #' + chosen.id) : '先选中一个物品或结构'}">${icon('palette')}替换贴图</button>
    </div>
    <div class="art-layout">
      <div class="stack">
        <button id="art-drop" aria-label="选择图片" title="PNG · JPG · WebP · BMP"><span>${icon('upload', 28)}<b>选择图片</b></span>
          <canvas id="art-pic" hidden></canvas><img id="art-image" alt="导入贴图预览" hidden>
        </button>
        <input type="file" id="art-file" accept=".png,.jpg,.jpeg,.webp,.bmp" hidden>
        <output id="art-info"></output>
      </div>
      <div class="stack art-list">
        <label class="field" for="art-search">部件库</label>
        ${searchBox('art-search', '部件名或标识符')}
        <div id="art-results" class="scroll"></div>
      </div>
    </div>
    <label class="field" id="art-name-label">装饰名称<input id="art-name" maxlength="60" placeholder="自定义装饰"></label>`,
    actionBtn('close', '', '取消', '', 'outline') + '<button id="apply-image" class="solid" disabled></button>',
    'medium texture-picker'
  )
  const button = $('#apply-image'),
    input = $('#art-file'),
    img = $('#art-image'),
    pic = $('#art-pic'),
    drop = $('#art-drop'),
    prompt = drop.querySelector('span'),
    name = $('#art-name'),
    info = $('#art-info'),
    results = $('#art-results')
  let use = target && canSkin ? 'skin' : 'place',
    photo = null,
    donor = null,
    url = null
  function tabs() {
    $$('[data-use]').forEach((b) => b.classList.toggle('active', b.dataset.use === use))
    $('#art-name-label').hidden = use === 'skin'
    button.innerHTML = icon('check') + (use === 'skin' ? `替换 #${chosen.id} 的贴图` : '放置装饰')
  }
  $$('[data-use]').forEach(
    (b) =>
      (b.onclick = () => {
        use = b.dataset.use
        tabs()
      })
  )
  function clearSource() {
    if (url) {
      URL.revokeObjectURL(url)
      url = null
      img.removeAttribute('src')
    }
    photo = donor = null
    img.hidden = pic.hidden = true
    prompt.hidden = false
    name.value = info.textContent = ''
    button.disabled = true
    results.querySelector('.active')?.classList.remove('active')
    m.querySelector('.dialog-error')?.remove()
  }
  function invalidImage() {
    clearSource()
    info.textContent = '无法读取图片'
  }
  function showPreview(node, width, height) {
    prompt.hidden = true
    node.hidden = false
    info.textContent = `${width} × ${height} px`
    button.disabled = false
  }
  const art = new Art(paint)
  function paint() {
    if (!pic.isConnected || !donor) return
    const sprite = app.catalog.prefabs[donor].sprite
    const image = art.image(sprite.texture)
    if (art.failed.has(sprite.texture)) return invalidImage()
    if (!image) return
    const [, , w, h] = sprite.src
    if (w <= 0 || h <= 0) return invalidImage()
    pic.width = 530
    pic.height = 400
    const g = pic.getContext('2d')
    const k = Math.min(498 / w, 368 / h)
    g.imageSmoothingQuality = 'high'
    g.imageSmoothingEnabled = k <= 2
    g.drawImage(image, ...sprite.src, (530 - w * k) / 2, (400 - h * k) / 2, w * k, h * k)
    showPreview(pic, w, h)
  }
  async function choose(file) {
    if (!file) return
    clearSource()
    const src = URL.createObjectURL(file)
    url = img.src = src
    try {
      await img.decode()
    } catch {
      if (url === src) invalidImage()
      return
    }
    if (url !== src || !img.isConnected) return
    photo = file
    name.value = file.name.replace(/\.[^.]+$/, '').slice(0, 60)
    img.classList.toggle('pixel-preview', Math.max(img.naturalWidth, img.naturalHeight) < 96)
    showPreview(img, img.naturalWidth, img.naturalHeight)
  }
  const paste = (ev) => {
    if (!drop.isConnected) return
    const f = ev.clipboardData.files[0]
    if (f?.type.startsWith('image/')) {
      ev.preventDefault()
      choose(f)
    }
  }
  document.addEventListener('paste', paste)
  m.addEventListener(
    'close',
    () => {
      document.removeEventListener('paste', paste)
      m.ondrop = null
      clearSource()
      art.clear()
    },
    { once: true }
  )
  drop.onclick = () => input.click()
  input.onchange = () => {
    choose(input.files[0])
    input.value = ''
  }
  m.ondrop = (ev) => {
    ev.preventDefault()
    ev.stopPropagation()
    if (ev.dataTransfer.files.length > 1) {
      clearSource()
      info.textContent = '请只选一张图片'
      return
    }
    choose(ev.dataTransfer.files[0])
  }
  function search() {
    const q = $('#art-search').value.toLowerCase().trim()
    const list = Object.values(app.catalog.prefabs).filter(
      (p) =>
        p.sprite &&
        (!p.hidden || p.custom) &&
        [p.name, p.sourceName, p.key, p.package].join(' ').toLowerCase().includes(q)
    )
    list.sort((a, b) => Number(b.key === q) - Number(a.key === q) || Number(!!b.custom) - Number(!!a.custom))
    results.innerHTML =
      list
        .slice(0, 100)
        .map(
          (p) =>
            `<button data-donor="${esc(p.key)}" class="obj-row${p.key === donor ? ' active' : ''}"><canvas data-pic="${esc(p.key)}" aria-hidden="true"></canvas><span>${esc(p.name)}<small>${esc(p.key)}</small></span>${icon('chevron-right', 14)}</button>`
        )
        .join('') || '<div class="empty">未找到匹配的部件</div>'
    results.scrollTop = 0
    app.requestIcons()
  }
  results.onscroll = app.requestIcons
  $('#art-search').oninput = search
  results.onclick = (ev) => {
    const entry = ev.target.closest('button')
    if (!entry) return
    clearSource()
    donor = entry.dataset.donor
    entry.classList.add('active')
    name.value = app.catalog.prefabs[donor].name
    paint()
  }
  button.onclick = () =>
    app.run(async () => {
      const skin = use === 'skin'
      button.disabled = true
      try {
        const args = {
          ...guard(app.scene),
          base: skin ? base : '',
          name: skin ? '' : name.value.trim(),
        }
        if (donor) args.fromPrefab = donor
        else args.data = await fileData(photo)
        if (!button.isConnected || !m.open) return
        const texture = await call('texture', args)
        if (!button.isConnected || !m.open) return
        if (texture.revision !== args.revision && (skin || point)) await app.refresh()
        if (skin) {
          await app.edit([{ op: 'skin', id: chosen.id, key: texture.key }], '更换贴图')
          close()
          toast('已更换 #' + chosen.id + ' 的贴图')
        } else if (point) {
          const [x, y] = point
          await app.edit(
            [
              {
                op: 'add',
                kind: 'Structure',
                identifier: texture.key,
                x: Math.round(x - texture.width / 2),
                y: Math.round(y + texture.height / 2),
              },
            ],
            '放置装饰',
            { selectCreated: true }
          )
          close()
          app.tool('select')
        } else {
          await app.refresh()
          close()
          app.place(texture.key)
        }
      } finally {
        button.disabled = false
      }
    })
  search()
  tabs()
  if (file) choose(file)
}
