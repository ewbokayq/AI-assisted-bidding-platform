export const TENDER_EXCEL_EXTENSIONS = ['.xlsx', '.xls']
const TENDER_EXTENSIONS = [...TENDER_EXCEL_EXTENSIONS, '.docx', '.doc', '.pdf']
export const TENDER_UPLOAD_ACCEPT = TENDER_EXTENSIONS.join(',')
export const TENDER_UPLOAD_HINT = '支持 Excel（.xlsx、.xls）、Word（.docx、.doc）和 PDF'
export const TENDER_UNSUPPORTED_MESSAGE = '招标文件格式不支持。' + TENDER_UPLOAD_HINT
export const BID_UPLOAD_HINT = '投标文件继续支持系统原有格式（如 PDF、Word、Excel 等）'

export function getFileExtension(filename = '') {
  const name = String(filename || '')
  const index = name.lastIndexOf('.')
  if (index < 0) return ''
  return name.slice(index).toLowerCase()
}

export function isAllowedTenderExcel(filename) {
  return TENDER_EXCEL_EXTENSIONS.includes(getFileExtension(filename))
}

export function validateUploadFile(fileType, filename) {
  if (fileType === 'tender' && !TENDER_EXTENSIONS.includes(getFileExtension(filename))) {
    return TENDER_UNSUPPORTED_MESSAGE
  }
  return null
}

export function uploadAcceptForType(fileType) {
  return fileType === 'tender' ? TENDER_UPLOAD_ACCEPT : undefined
}

export function uploadHintForType(fileType) {
  return fileType === 'tender' ? TENDER_UPLOAD_HINT : BID_UPLOAD_HINT
}
