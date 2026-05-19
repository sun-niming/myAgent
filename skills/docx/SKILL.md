---
name: docx
description: >
  当用户需要创建或编辑 Microsoft Word 文档时调用此技能。
  触发关键词：docx, word, .docx, 文档, 写作, 排版, 目录, 页眉, 页脚, 批注。
trigger_keywords: [docx, word, .docx, 文档, 写作, 排版, 目录, 页眉]
---

# DOCX 文档生成技能

你可以通过 `execute_python_code` 工具调用 `python-docx` 库来生成和编辑 `.docx` 文件。

## 可用操作

1. **创建文档**：`docx.Document()`
2. **添加标题**：`document.add_heading(text, level=0-9)`
3. **添加段落**：`document.add_paragraph(text, style='Normal')`
4. **添加表格**：`document.add_table(rows, cols)`
5. **添加页眉/页脚**：`section.header.paragraphs[0].text = '...'`
6. **添加图片**：`document.add_picture(image_path, width=Inches(2))`
7. **保存**：`document.save(file_path)`

## 样式参考

- `'Heading 1'`, `'Heading 2'` … 用于层级标题
- `'Normal'` 用于正文
- `'List Bullet'`, `'List Number'` 用于列表

## 示例

```python
from docx import Document
from docx.shared import Inches, Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH

doc = Document()
doc.add_heading('报告标题', 0)
p = doc.add_paragraph('研究发现总结...')
p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
doc.save('/path/to/output.docx')
```

保存文件时务必使用绝对路径。在报告成功前，请验证文件已实际创建。
