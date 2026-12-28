const columnLettersToIndex = (letters) => {
  let value = 0
  const text = String(letters || '').toUpperCase()
  for (const char of text) {
    if (char < 'A' || char > 'Z') continue
    value = value * 26 + (char.charCodeAt(0) - 64)
  }
  return value
}

const parseCellRange = (range) => {
  const matched = String(range || '').toUpperCase().match(/^([A-Z]+)(\d+):([A-Z]+)(\d+)$/)
  if (!matched) return null
  const startCol = columnLettersToIndex(matched[1])
  const startRow = Number(matched[2])
  const endCol = columnLettersToIndex(matched[3])
  const endRow = Number(matched[4])
  if (!startCol || !startRow || !endCol || !endRow) return null
  return { startCol, startRow, endCol, endRow }
}

export const normalizeTableForPreview = (table) => {
  const headers = Array.isArray(table?.headers) ? table.headers : []
  const rows = Array.isArray(table?.rows) ? table.rows : []
  const mergedCells = Array.isArray(table?.merged_cells) ? table.merged_cells : []
  const headerRows = headers.map((row) => [...row])
  const bodyRows = rows
    .map((row) => {
      const byCol = {}
      for (const cell of row?.cells || []) {
        const col = Number(cell?.col_index || 0)
        if (col > 0) {
          byCol[col] = {
            value: String(cell?.value || ''),
            images: Array.isArray(cell?.images) ? cell.images : []
          }
        }
      }
      return {
        rowIndex: Number(row?.row_index || 0),
        byCol
      }
    })
    .sort((a, b) => a.rowIndex - b.rowIndex)

  let maxCol = 1
  for (const hr of headerRows) maxCol = Math.max(maxCol, hr.length)
  for (const row of bodyRows) {
    for (const colKey of Object.keys(row.byCol)) {
      maxCol = Math.max(maxCol, Number(colKey))
    }
  }
  for (const merged of mergedCells) {
    const parsed = parseCellRange(merged?.range)
    if (parsed) maxCol = Math.max(maxCol, parsed.endCol)
  }

  const displayRows = []
  for (const hr of headerRows) {
    const values = Array.from({ length: maxCol }, (_, idx) => String(hr[idx] || ''))
    displayRows.push({
      kind: 'header',
      sourceRowNo: displayRows.length + 1,
      cells: values.map((value, colIdx) => ({
        value,
        colIndex: colIdx + 1,
        hidden: false,
        rowspan: 1,
        colspan: 1
      }))
    })
  }
  for (const row of bodyRows) {
    displayRows.push({
      kind: 'body',
      sourceRowNo: row.rowIndex || null,
      cells: Array.from({ length: maxCol }, (_, colIdx) => {
        const cellData = row.byCol[colIdx + 1] || { value: '' }
        return {
          value: String(cellData.value || ''),
          colIndex: colIdx + 1,
          hidden: false,
          rowspan: 1,
          colspan: 1
        }
      })
    })
  }

  const sourceRowToDisplay = new Map()
  displayRows.forEach((row, idx) => {
    if (row.sourceRowNo != null) sourceRowToDisplay.set(Number(row.sourceRowNo), idx + 1)
  })

  for (const merged of mergedCells) {
    const parsed = parseCellRange(merged?.range)
    if (!parsed) continue
    const startDisplayRow = sourceRowToDisplay.get(parsed.startRow)
    const endDisplayRow = sourceRowToDisplay.get(parsed.endRow)
    if (!startDisplayRow || !endDisplayRow) continue
    if (startDisplayRow < 1 || endDisplayRow > displayRows.length || parsed.startCol > maxCol) continue
    const anchor = displayRows[startDisplayRow - 1]?.cells?.[parsed.startCol - 1]
    if (!anchor) continue
    anchor.rowspan = Math.max(1, endDisplayRow - startDisplayRow + 1)
    anchor.colspan = Math.max(1, parsed.endCol - parsed.startCol + 1)
    for (let r = startDisplayRow; r <= endDisplayRow; r += 1) {
      for (let c = parsed.startCol; c <= parsed.endCol; c += 1) {
        if (r === startDisplayRow && c === parsed.startCol) continue
        const cell = displayRows[r - 1]?.cells?.[c - 1]
        if (cell) cell.hidden = true
      }
    }
  }

  return {
    ...table,
    previewRows: displayRows,
    previewColCount: maxCol
  }
}
