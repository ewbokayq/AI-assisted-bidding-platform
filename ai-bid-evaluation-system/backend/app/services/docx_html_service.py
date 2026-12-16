import logging
from pathlib import Path

import mammoth


logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
OFFICE_EXTENSIONS = {".xlsx", ".xls", ".pptx", ".ppt"}


class DocxHtmlService:
    def convert_docx_to_html(self, source_path: Path, output_path: Path) -> str:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with source_path.open("rb") as docx_file:
            result = mammoth.convert_to_html(docx_file)
        html_body = result.value or ""
        warnings = result.messages or []
        if warnings:
            logger.info("DOCX 转 HTML 警告：%s", warnings[:3])

        html = self._wrap_html(html_body, source_path.name)
        output_path.write_text(html, encoding="utf-8")
        return str(output_path)

    def _wrap_html(self, body: str, title: str) -> str:
        return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", Arial, sans-serif;
      line-height: 1.6;
      color: #1d1d1f;
      padding: 24px 32px;
      max-width: 920px;
      margin: 0 auto;
      background: #fff;
    }}
    img {{ max-width: 100%; height: auto; }}
    table {{ border-collapse: collapse; width: 100%; margin: 12px 0; }}
    td, th {{ border: 1px solid #d2d2d7; padding: 8px; }}
    p {{ margin: 0.6em 0; }}
  </style>
</head>
<body>
{body}
</body>
</html>"""


docx_html_service = DocxHtmlService()
