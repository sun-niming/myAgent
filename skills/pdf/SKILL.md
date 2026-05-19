---
name: pdf
description: >
  当用户需要创建或操作 PDF 文档时调用此技能。
  触发关键词：pdf, PDF, .pdf, 生成pdf, 导出pdf, 电子文档, 版式打印。
trigger_keywords: [pdf, PDF, .pdf, 生成pdf, 导出pdf, 电子文档]
---

# PDF 文档生成技能

你可以通过 `execute_python_code` 工具调用 `fpdf2` 库来生成 PDF 文件。

## 可用操作

1. **创建文档**：`fpdf.FPDF()`
2. **添加页面**：`pdf.add_page()`
3. **设置字体**：`pdf.set_font('Arial', size=12)`
4. **添加文本**：`pdf.cell(200, 10, txt='...', ln=True)`
5. **添加多行文本**：`pdf.multi_cell(0, 10, txt='...')`
6. **添加图片**：`pdf.image('img.png', x=10, y=10, w=50)`
7. **保存**：`pdf.output('/path/to/output.pdf')`

## 字体与编码

如需显示中文，可使用 `pdf.add_font('fireflysung', '', 'fireflysung.ttf', uni=True)`
或内置的 Unicode 字体。请确保 TTF 字体文件已放在工作目录下。

## 示例

```python
from fpdf import FPDF

pdf = FPDF()
pdf.add_page()
pdf.set_font('Arial', size=12)
pdf.cell(200, 10, txt='报告标题', ln=True, align='C')
pdf.multi_cell(0, 10, txt='这是正文内容...')
pdf.output('/path/to/output.pdf')
```

保存文件时务必使用绝对路径。在报告成功前，请验证 PDF 已实际创建。
