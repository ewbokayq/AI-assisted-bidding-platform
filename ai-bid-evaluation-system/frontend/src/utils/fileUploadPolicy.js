/** Tender uploads are Excel-only; bid uploads keep existing unrestricted formats. */

export const TENDER_EXCEL_EXTENSIONS = ['.xlsx', '.xls']
export const TENDER_UPLOAD_ACCEPT = '.xlsx,.xls'
export const TENDER_UPLOAD_HINT = '仅支持 Excel 文件（.xlsx、.xls）'
export const TENDER_UNSUPPORTED_MESSAGE = '招标文件格式不支持，仅支持 Excel 文件（.xlsx、.xls）'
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
  if (fileType === 'tender' && !isAllowedTenderExcel(filename)) {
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
