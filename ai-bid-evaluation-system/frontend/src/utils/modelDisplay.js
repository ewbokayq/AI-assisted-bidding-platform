const DISPLAY_NAME_ALIASES = {
  'DeepSeek 4': 'DeepSeek-v4'
}

export function normalizeModelDisplayName(name) {
  const text = String(name || '').trim()
  return DISPLAY_NAME_ALIASES[text] || text
}
