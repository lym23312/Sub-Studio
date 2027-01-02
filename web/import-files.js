const selectionError = '请选中一份存档'

export function fileData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

function addSave(current, file) {
  if (!/\.save$/i.test(file.name)) return current
  if (current) throw Error(selectionError)
  return file
}

export function pickFile(files, folder = false) {
  if (!folder) {
    if (files.length > 1) throw Error(selectionError)
    return files[0] ?? null
  }
  let save
  for (const file of files) save = addSave(save, file)
  if (!save) throw Error(selectionError)
  return save
}

async function readFolder(root) {
  const folders = [root]
  let save
  while (folders.length) {
    const reader = folders.pop().createReader()
    for (;;) {
      const batch = await new Promise((resolve, reject) =>
        reader.readEntries(resolve, () => reject(Error('无法读取存档文件夹，请直接选择 .save 文件')))
      )
      if (!batch.length) break
      for (const entry of batch) {
        if (entry.isDirectory) folders.push(entry)
        else if (entry.isFile) save = addSave(save, entry)
      }
    }
  }
  if (!save) throw Error(selectionError)
  return new Promise((resolve, reject) =>
    save.file(resolve, () => reject(Error('无法读取存档，请重新选择文件')))
  )
}

export async function dropFile(dataTransfer) {
  const items = Array.from(dataTransfer.items ?? []).filter((item) => item.kind === 'file')
  if (items.length > 1) throw Error(selectionError)
  const file = pickFile(dataTransfer.files)
  const entry = items[0]?.webkitGetAsEntry?.()
  return entry?.isDirectory ? readFolder(entry) : file
}
