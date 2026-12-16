export function fileStem(name) {
  return String(name || '').replace(/\.[^.]+$/, '') || '未命名方面'
}

export function collectScoreLeaves(node) {
  const children = node?.children || []
  if (children.length) {
    return children.flatMap((child) => collectScoreLeaves(child))
  }
  if (node?.node_type === 'item' || node?.score_item_id || node?.ai_score_result) {
    return [node]
  }
  return []
}

function hasSuggestedScore(leaf) {
  const score = leaf?.ai_score_result?.suggested_score
  return score != null && score !== ''
}

export function summarizeAspectCard(card) {
  const leaves = card.leaves || []
  const scored = leaves.filter(hasSuggestedScore)
  const maxValues = leaves
    .map((leaf) => leaf.max_score)
    .filter((value) => value != null && value !== '')
  const maxScore = maxValues.length ? maxValues.reduce((sum, value) => sum + Number(value), 0) : null
  let status = 'pending'
  if (leaves.length && scored.length === leaves.length) status = 'ready'
  else if (scored.length) status = 'incomplete'
  const suggestedScore = status === 'ready'
    ? scored.reduce((sum, leaf) => sum + Number(leaf.ai_score_result.suggested_score), 0)
    : null
  return {
    ...card,
    status,
    suggestedScore,
    maxScore,
    statusText: status === 'incomplete' ? '未完成' : '待评分'
  }
}

export function buildAspectScoreCards({ tenderFiles = [], selectedTenderFileIds = [], scoreTree = [] } = {}) {
  const selected = selectedTenderFileIds.map((id) => Number(id))
  const files = new Map(tenderFiles.map((file) => [Number(file.id), file]))
  const cards = new Map()
  const ensure = (fileId) => {
    const id = Number(fileId)
    if (!cards.has(id)) {
      const file = files.get(id)
      cards.set(id, {
        id,
        tenderFileId: id,
        name: fileStem(file?.original_filename || file?.filename),
        leaves: []
      })
    }
    return cards.get(id)
  }
  const ids = selected.length ? selected : []
  ids.forEach(ensure)
  for (const root of scoreTree || []) {
    const fileId = Number(root.tender_file_id || root.source_file_id || root.file_id)
    if (!Number.isFinite(fileId)) continue
    if (selected.length && !selected.includes(fileId)) continue
    const card = ensure(fileId)
    card.name = root.title || root.category || card.name
    card.leaves = collectScoreLeaves(root)
  }
  const orderedIds = selected.length ? selected : [...cards.keys()]
  return orderedIds.filter((id) => cards.has(id)).map((id) => summarizeAspectCard(cards.get(id)))
}
