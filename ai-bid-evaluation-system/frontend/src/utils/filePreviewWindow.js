/**
 * Open attachment preview in a new browser tab.
 * Must be called synchronously from a user click handler (before any await).
 * Do not pass width/height/popup features — those force a separate window.
 */

export function buildFilePreviewPath(file) {
  const fileId = file?.id
  const projectId = file?.project_id
  if (fileId == null || projectId == null || projectId === '') {
    return null
  }
  return `/file-preview/${encodeURIComponent(String(fileId))}?projectId=${encodeURIComponent(String(projectId))}`
}

/**
 * @returns {{ opened: boolean, path: string|null, blocked: boolean }}
 */
export function openFilePreviewWindow(file, openFn = window.open.bind(window)) {
  const path = buildFilePreviewPath(file)
  if (!path) {
    return { opened: false, path: null, blocked: false }
  }
  // Omit window features so the browser opens a normal tab (not a sized popup).
  const previewWindow = openFn(path, '_blank')
  if (!previewWindow) {
    return { opened: false, path, blocked: true }
  }
  try {
    previewWindow.opener = null
  } catch {
    /* cross-version / browser policy */
  }
  return { opened: true, path, blocked: false }
}
