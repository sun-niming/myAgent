---
name: file_reader
description: >
  当用户询问文件内容时，使用此技能读取文本类文件。
  触发场景：.txt, .md, .json, .csv, .py, .log, .yaml, .yml, .xml, .html。
  不适用于 .docx 或 .pdf（请使用 docx/pdf 技能）。
trigger_keywords: [read file, 读取文件, 查看文件, file content, .txt, .md, .csv, .json]
---

# 文件读取技能

使用内置的 `read_text_file` 工具读取纯文本文件。
对于二进制或格式化的文件，请通过 `execute_python_code` 配合相应库处理。

## 使用规则

- 读取前始终验证文件路径是否存在。
- 对于大文件（>10MB），建议分块读取或使用 RAG 的 `knowledge_ingest` 工具。
- 读取后向用户总结内容，而非直接倾倒原始文本。
