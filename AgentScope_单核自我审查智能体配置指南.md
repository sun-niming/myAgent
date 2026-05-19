# AgentScope 单核自我审查智能体 完整配置指南

> **版本兼容**: AgentScope v1.0+ (Python >= 3.10)
>
> **核心能力**: 单核 ReActAgent | 自我审查模式 | .docx 写作 | PDF 制作 | 指定目录文件操作 | 高文本阅读理解 (RAG)

---

## 目录

- [1. 总体架构设计](#1-总体架构设计)
- [2. 环境准备与依赖安装](#2-环境准备与依赖安装)
- [3. 工作目录结构](#3-工作目录结构)
- [4. Agent 核心代码 (`agent.py`)](#4-agent-核心代码-agentpy)
- [5. MCP Server 配置 (`mcp_config.json`)](#5-mcp-server-配置-mcp_configjson)
- [6. Skill 配置 (`active_skills/`)](#6-skill-配置-active_skills)
- [7. RAG 知识库配置](#7-rag-知识库配置)
- [8. 启动与运行](#8-启动与运行)
- [9. 使用示例](#9-使用示例)
- [10. 版本兼容性说明](#10-版本兼容性说明)
- [11. 常见问题排查](#11-常见问题排查)

---

## 1. 总体架构设计

```
┌─────────────────────────────────────────┐
│      单核 ReActAgent (自我审查模式)      │
│  ┌─────────────────────────────────┐    │
│  │  sys_prompt 内嵌 Self-Critique  │    │
│  │  指令 + Sequential Thinking 工具 │    │
│  └─────────────────────────────────┘    │
│                   │                    │
│    ┌──────────────┼──────────────┐    │
│    ▼              ▼              ▼    │
│  Skill 层      MCP 层      内置工具层   │
│  • docx       • filesystem   • RAG    │
│  • pdf        • sequentialthinking    │
│  • file_reader • ragflow-mcp          │
└─────────────────────────────────────────┘
```

**设计原则**:
- **单核**: 仅实例化 1 个 `ReActAgent`，所有任务在其 Reasoning-Acting 循环内完成
- **自我审查**: 通过系统提示词强制要求 Agent 在每次工具调用后、输出最终答案前执行 `Check → Critique → Revise` 三步自检；并外挂 `sequentialthinking` MCP 提供结构化思维修订能力
- **高文本阅读理解**: 采用 AgentScope 原生 **RAG 模块**（Reader → Embedding → Qdrant 向量存储）作为主力，配合 `file_reader` Skill 做轻量文本提取
- **文档生成**: `docx` / `pdf` Skill 负责 Office 级精细操作，通过代码执行工具调用 `python-docx` / `fpdf2` 实现；`filesystem` MCP 负责指定目录的读写权限管控

---

## 2. 环境准备与依赖安装

### 2.1 系统要求

- **Python**: >= 3.10
- **Node.js**: >= 18 (MCP Server 依赖 `npx`)
- **操作系统**: Linux / macOS / Windows (WSL2 推荐)

### 2.2 安装 AgentScope

```bash
pip install agentscope
```

### 2.3 安装文档处理与辅助依赖

```bash
# Word 文档生成
pip install python-docx

# PDF 文档生成
pip install fpdf2

# PDF 文本提取（RAG 知识库用）
pip install pdfplumber PyPDF2

# 向量数据库（RAG 知识库用，可选但推荐）
pip install qdrant-client

# OpenAI Embedding（可替换为你的 Embedding 提供商）
pip install openai

# MCP SDK（AgentScope v1.0+ 已内置，单独安装备用）
pip install mcp
```

### 2.4 验证安装

```bash
python -c "import agentscope; print(agentscope.__version__)"
node --version
npx --version
```

---

## 3. 工作目录结构

在你的项目根目录（例如 `~/my-agent-project`）下创建以下结构：

```
my-agent-project/
├── agent.py                 # 核心 Agent 启动脚本
├── mcp_config.json          # MCP Server 配置文件
├── model_config.json        # LLM 模型配置文件（可选，也可硬编码在 agent.py 中）
├── active_skills/           # Skill 存放目录
│   ├── docx/
│   │   └── SKILL.md
│   ├── pdf/
│   │   └── SKILL.md
│   └── file_reader/
│       └── SKILL.md
└── workspace/               # Agent 可操作的工作目录（filesystem MCP 白名单）
    ├── input/               # 输入文件存放处
    ├── output/              # 生成文档输出处
    └── rag_storage/         # RAG 向量数据库本地持久化路径（可选）
```

创建目录的命令：

```bash
mkdir -p my-agent-project/{active_skills/{docx,pdf,file_reader},workspace/{input,output,rag_storage}}
cd my-agent-project
```

---

## 4. Agent 核心代码 (`agent.py`)

> **重要**: AgentScope v1.0+ 的 API 与旧版 (v0.1.x) 有**重大变化**。以下代码使用新版 API，
> 导入路径为 `agentscope.tool.Toolkit`，注册方法为 `register_tool_function()`。
> 如果你的环境是旧版，请参考 [第 10 节](#10-版本兼容性说明)。

### 4.1 完整代码

将以下代码保存为 `agent.py`：

```python
"""
AgentScope 单核自我审查智能体 - v1.0+ 兼容版
功能: .docx 写作、PDF 制作、指定目录文件操作、高文本阅读理解
"""

import asyncio
import json
import os
import re
from typing import Any

import agentscope
from agentscope.agent import ReActAgent
from agentscope.formatter import OpenAIChatFormatter
from agentscope.memory import InMemoryMemory
from agentscope.message import Msg
from agentscope.tool import (
    Toolkit,
    execute_python_code,
    execute_shell_command,
    read_text_file,
    write_text_file,
)


# ───────────────────────────────────────────────
# 0. 自我审查模式 System Prompt
# ───────────────────────────────────────────────
SELF_CRITIQUE_PROMPT = """\
You are a single-core autonomous agent with high reliability and deep reading comprehension capabilities.

[SELF-REVIEW PROTOCOL - MANDATORY]
Before ANY final output, you MUST execute the following review loop:

Step 1 - CHECK: Re-read the user's original request. Did you address ALL constraints and requirements?
Step 2 - CRITIQUE: Identify at least one weakness in your draft (e.g., missing edge case, imprecise wording, formatting error, incomplete citation, logical inconsistency, shallow reading comprehension).
Step 3 - REVISE: Fix the identified weakness and produce the final answer.

When using tools (docx/pdf/filesystem/RAG/execute_code):
- After observing tool results, ask yourself: "Is this result trustworthy? Any misinterpretation?"
- If uncertain, re-call the tool with refined parameters instead of fabricating information.
- Always verify file operations succeeded before claiming completion.

Document writing guidelines:
- For .docx: Use python-docx library via execute_python_code tool. Support headings, tables, styles, page headers/footers.
- For PDF: Use fpdf2 or reportlab library via execute_python_code tool. Support text layout, images, multi-page.
- For file operations: Use the provided filesystem tools which are restricted to allowed directories.
- For deep text reading: Use the knowledge_ingest and knowledge_retrieve tools. Always ingest documents before retrieving.

You have access to document generation skills, file system operations, and deep text comprehension via RAG. Use them proactively and wisely.
"""


# ───────────────────────────────────────────────
# 1. RAG 知识库 (高文本阅读理解)
# ───────────────────────────────────────────────
class DeepReadingRAG:
    """基于滑动窗口切分 + 关键词评分的轻量 RAG 实现。
    生产环境建议替换为 Qdrant/Chroma + OpenAI Embedding 的完整方案。
    """

    def __init__(self):
        self.documents: list[dict[str, Any]] = []

    def ingest_text(self, file_path: str) -> str:
        """读取文本文件并切分入库。"""
        if not os.path.exists(file_path):
            return f"Error: File not found: {file_path}"
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
            chunks = self._chunk_text(content, chunk_size=500, overlap=50)
            for i, chunk in enumerate(chunks):
                self.documents.append({
                    "id": f"{os.path.basename(file_path)}_chunk_{i}",
                    "content": chunk,
                    "source": file_path,
                })
            return f"Successfully ingested {len(chunks)} chunks from {file_path}"
        except Exception as e:
            return f"Error ingesting {file_path}: {str(e)}"

    def ingest_pdf(self, file_path: str) -> str:
        """提取 PDF 文本并入库。"""
        if not os.path.exists(file_path):
            return f"Error: File not found: {file_path}"
        try:
            # 优先使用 pdfplumber，回退到 PyPDF2
            try:
                import pdfplumber
                full_text = ""
                with pdfplumber.open(file_path) as pdf:
                    for i, page in enumerate(pdf.pages):
                        text = page.extract_text()
                        if text:
                            full_text += f"\n--- Page {i+1} ---\n{text}"
            except ImportError:
                from PyPDF2 import PdfReader
                reader = PdfReader(file_path)
                full_text = ""
                for i, page in enumerate(reader.pages):
                    full_text += f"\n--- Page {i+1} ---\n{page.extract_text() or ''}"

            chunks = self._chunk_text(full_text, chunk_size=500, overlap=50)
            for i, chunk in enumerate(chunks):
                self.documents.append({
                    "id": f"{os.path.basename(file_path)}_chunk_{i}",
                    "content": chunk,
                    "source": file_path,
                })
            return f"Successfully ingested {len(chunks)} chunks from PDF {file_path}"
        except Exception as e:
            return f"Error ingesting PDF {file_path}: {str(e)}"

    def _chunk_text(self, text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
        """滑动窗口切分文本，优先在句子边界截断。"""
        chunks = []
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            if end < len(text):
                for sep in ["\n\n", "\n", ". ", "。", "; "]:
                    pos = text.rfind(sep, start, end)
                    if pos > start + chunk_size // 2:
                        end = pos + len(sep)
                        break
            chunks.append(text[start:end].strip())
            start = end - overlap if end < len(text) else end
        return [c for c in chunks if c]

    def retrieve(self, query: str, top_k: int = 5) -> str:
        """基于关键词 + 位置加权的简单检索。"""
        keywords = [w.lower() for w in re.findall(r"\b\w+\b", query) if len(w) > 2]
        if not keywords:
            keywords = [query.lower()]

        scored = []
        for doc in self.documents:
            content_lower = doc["content"].lower()
            score = sum(1 for kw in keywords if kw in content_lower)
            first_100 = content_lower[:100]
            score += sum(2 for kw in keywords if kw in first_100)
            if score > 0:
                scored.append((score, doc))

        scored.sort(key=lambda x: x[0], reverse=True)
        top_docs = scored[:top_k]

        if not top_docs:
            return "No relevant documents found. Please ingest documents first using knowledge_ingest tool."

        results = []
        for score, doc in top_docs:
            results.append(
                f"[Relevance: {score}] Source: {doc['source']}\n{doc['content'][:800]}"
            )
        return "\n\n---\n\n".join(results)


# ───────────────────────────────────────────────
# 2. 主程序: 构建单核自我审查 Agent
# ───────────────────────────────────────────────

async def main():
    # ── 2.1 AgentScope 全局初始化 ──
    # 请替换 model_configs 为你实际使用的 LLM 配置
    agentscope.init(
        model_configs=[
            {
                "config_name": "your-llm",
                "model_type": "openai_chat",  # 可选: dashscope_chat, anthropic, etc.
                "model_name": "gpt-4o",
                # "api_key": "sk-xxxxxxxx",
                # "base_url": "https://api.openai.com/v1",
            }
        ]
    )

    # ── 2.2 构建 Toolkit (v1.0+ 新版 API) ──
    toolkit = Toolkit()

    # 注册 AgentScope 内置工具
    toolkit.register_tool_function(execute_python_code)
    toolkit.register_tool_function(execute_shell_command)
    toolkit.register_tool_function(read_text_file)
    toolkit.register_tool_function(write_text_file)

    # ── 2.3 注册 MCP Servers ──
    # 从 mcp_config.json 加载配置并注册
    mcp_config_path = os.path.join(os.path.dirname(__file__), "mcp_config.json")
    if os.path.exists(mcp_config_path):
        with open(mcp_config_path, "r", encoding="utf-8") as f:
            mcp_configs = json.load(f)
        try:
            toolkit.add_mcp_servers(server_configs=mcp_configs)
            print("[OK] MCP servers registered via toolkit.add_mcp_servers")
        except AttributeError:
            print("[WARN] toolkit.add_mcp_servers unavailable; MCP tools need manual wrapper.")
    else:
        print(f"[WARN] MCP config not found at {mcp_config_path}, skipping MCP registration.")

    # ── 2.4 注册 RAG 知识库工具 ──
    rag = DeepReadingRAG()

    def knowledge_ingest(file_path: str) -> str:
        """Ingest a document (txt/md/pdf) into the knowledge base for deep reading comprehension.
        
        Args:
            file_path: Absolute or relative path to the document.
        
        Returns:
            Status message indicating success or failure.
        """
        if file_path.lower().endswith(".pdf"):
            return rag.ingest_pdf(file_path)
        return rag.ingest_text(file_path)

    def knowledge_retrieve(query: str, top_k: int = 5) -> str:
        """Retrieve relevant document chunks based on semantic query.
        Use this for deep text comprehension tasks after ingesting documents.
        
        Args:
            query: The question or topic to search for.
            top_k: Number of top relevant chunks to return (default 5).
        
        Returns:
            Concatenated relevant text chunks with source annotations.
        """
        return rag.retrieve(query, top_k)

    toolkit.register_tool_function(knowledge_ingest)
    toolkit.register_tool_function(knowledge_retrieve)

    # ── 2.5 查看已注册工具列表（调试）──
    print("\n[Registered Tools]")
    try:
        schemas = toolkit.get_json_schemas()
        for tool in schemas:
            name = tool["function"]["name"]
            desc = tool["function"].get("description", "")[:60]
            print(f"  - {name}: {desc}...")
    except Exception:
        print("  (Unable to enumerate tools - this is normal if MCP servers are active)")

    # ── 2.6 实例化单核 ReActAgent (自我审查模式) ──
    agent = ReActAgent(
        name="CoreAssistant",
        sys_prompt=SELF_CRITIQUE_PROMPT,
        model_config_name="your-llm",  # 必须匹配上方 model_configs 中的 config_name
        memory=InMemoryMemory(),
        formatter=OpenAIChatFormatter(),
        toolkit=toolkit,
        max_iters=20,  # 最大迭代次数（含工具调用），防止无限循环
    )

    print("\n[OK] Single-core self-critique agent initialized successfully!")
    print("=" * 60)

    # ── 2.7 运行交互循环 ──
    print("\nAgent is ready. Type your request below (or 'quit' to exit):\n")
    while True:
        try:
            user_input = input("[User] ")
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break

        if user_input.strip().lower() in {"quit", "exit", "q"}:
            break

        msg = Msg(name="user", role="user", content=user_input)
        response = await agent(msg)
        print(f"\n[Agent] {response.content}\n")


# ───────────────────────────────────────────────
# 3. 版本兼容性检测 (可选调试)
# ───────────────────────────────────────────────

def check_agentscope_version():
    """检测当前 AgentScope 版本并给出兼容提示。"""
    try:
        import agentscope
        version = getattr(agentscope, "__version__", "unknown")
        print(f"Detected AgentScope version: {version}")

        has_service = False
        has_tool = False
        try:
            from agentscope.service import ServiceToolkit
            has_service = True
        except ImportError:
            pass
        try:
            from agentscope.tool import Toolkit
            has_tool = True
        except ImportError:
            pass

        print(f"  agentscope.service module: {'Available (v0.1.x API)' if has_service else 'Not found'}")
        print(f"  agentscope.tool module:    {'Available (v1.0+ API)' if has_tool else 'Not found'}")

        if has_service and not has_tool:
            print("\n[WARN] You are using AgentScope v0.1.x. Please use the legacy API:")
            print("  from agentscope.service import ServiceToolkit")
            print("  toolkit = ServiceToolkit()")
            print("  toolkit.add(tool_func)")
        elif has_tool:
            print("\n[OK] You are using AgentScope v1.0+. The script should work.")
        else:
            print("\n[ERROR] Cannot detect valid AgentScope installation.")
    except Exception as e:
        print(f"[ERROR] Failed to detect AgentScope: {e}")


if __name__ == "__main__":
    check_agentscope_version()
    print("=" * 60)
    asyncio.run(main())
```

### 4.2 关键配置说明

| 配置项 | 位置 | 说明 |
|--------|------|------|
| **LLM 配置** | `agentscope.init()` 中 `model_configs` | 填入你的 API Key、Base URL、模型名称 |
| **config_name** | `model_configs[0]["config_name"]` | 必须与 `ReActAgent` 的 `model_config_name` 参数一致 |
| **MCP 配置路径** | `mcp_config_path` | 默认读取同目录下的 `mcp_config.json` |
| **工作目录** | `workspace/` | MCP filesystem 白名单限定此目录 |
| **max_iters** | `ReActAgent` 构造参数 | 防止 Agent 无限循环，默认 20 次迭代 |

---

## 5. MCP Server 配置 (`mcp_config.json`)

在 `agent.py` 同级目录创建 `mcp_config.json`：

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": [
        "-y",
        "@modelcontextprotocol/server-filesystem",
        "/absolute/path/to/your/workspace"
      ]
    },
    "sequential-thinking": {
      "command": "npx",
      "args": [
        "-y",
        "@modelcontextprotocol/server-sequentialthinking"
      ]
    },
    "ragflow": {
      "command": "uvx",
      "args": ["ragflow-mcp"],
      "env": {
        "RAGFLOW_API_KEY": "your-ragflow-api-key",
        "RAGFLOW_BASE_URL": "http://localhost:9380"
      }
    }
  }
}
```

### 5.1 MCP Server 说明

| Server | 功能 | 必要性 |
|--------|------|--------|
| **filesystem** | 限定目录的文件操作（读/写/列目录/搜索/移动/复制） | **必需** |
| **sequentialthinking** | 结构化顺序思考、动态修订、分支推理、假设验证 | **推荐** |
| **ragflow** | 企业级 RAG（语义检索、文档解析、GraphRAG） | 可选 |

### 5.2 路径配置要点

- **filesystem** 的 `<allowed-dir>` 必须填**绝对路径**，例如 `/home/username/my-agent-project/workspace`
- Agent 只能在此目录及其子目录内操作文件，超出范围会报错
- 建议将 `workspace/` 作为唯一可操作目录，其下分 `input/`、`output/`、`rag_storage/`

---

## 6. Skill 配置 (`active_skills/`)

AgentScope / CoPaw 采用 **SKILL.md 渐进式披露** 架构：Agent 启动时只加载 Skill 元数据（~100 tokens），触发时才加载完整指令（~5000 tokens），因此可以给单核 Agent 挂载大量 Skill 而不影响上下文性能。

### 6.1 目录结构

```
active_skills/
├── docx/
│   └── SKILL.md
├── pdf/
│   └── SKILL.md
└── file_reader/
    └── SKILL.md
```

### 6.2 `docx/SKILL.md`

```markdown
---
name: docx
description: >
  Use this skill whenever the user wants to create or edit Microsoft Word documents.
  Trigger especially when user mentions: docx, word, .docx, 文档, 写作, 排版, 目录, 页眉, 页脚, 批注.
trigger_keywords: [docx, word, .docx, 文档, 写作, 排版, 目录, 页眉]
---

# DOCX Document Skill

You can generate and edit .docx files using the `python-docx` library via the `execute_python_code` tool.

## Available Operations

1. **Create document**: `docx.Document()`
2. **Add headings**: `document.add_heading(text, level=0-9)`
3. **Add paragraphs**: `document.add_paragraph(text, style='Normal')`
4. **Add tables**: `document.add_table(rows, cols)`
5. **Add page header/footer**: `section.header.paragraphs[0].text = '...'`
6. **Add picture**: `document.add_picture(image_path, width=Inches(2))`
7. **Save**: `document.save(file_path)`

## Style Reference

- 'Heading 1', 'Heading 2' ... for hierarchical headings
- 'Normal' for body text
- 'List Bullet', 'List Number' for lists

## Example

```python
from docx import Document
from docx.shared import Inches, Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH

doc = Document()
doc.add_heading('Report Title', 0)
p = doc.add_paragraph('Summary of findings...')
p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
doc.save('/path/to/output.docx')
```

Always use absolute paths when saving files. Verify the file was created before reporting success.
```

### 6.3 `pdf/SKILL.md`

```markdown
---
name: pdf
description: >
  Use this skill whenever the user wants to create or manipulate PDF documents.
  Trigger especially when user mentions: pdf, PDF, .pdf, 生成pdf, 导出pdf, 电子文档, 版式打印.
trigger_keywords: [pdf, PDF, .pdf, 生成pdf, 导出pdf, 电子文档]
---

# PDF Document Skill

You can generate PDF files using the `fpdf2` library via the `execute_python_code` tool.

## Available Operations

1. **Create document**: `fpdf.FPDF()`
2. **Add page**: `pdf.add_page()`
3. **Set font**: `pdf.set_font('Arial', size=12)`
4. **Add text**: `pdf.cell(200, 10, txt='...', ln=True)`
5. **Add multi-line text**: `pdf.multi_cell(0, 10, txt='...')`
6. **Add image**: `pdf.image('img.png', x=10, y=10, w=50)`
7. **Save**: `pdf.output('/path/to/output.pdf')`

## Font & Encoding

For Chinese text, use `pdf.add_font('fireflysung', '', 'fireflysung.ttf', uni=True)`
or use built-in Unicode fonts. If Chinese characters are needed, ensure a TTF font file
exists in the workspace.

## Example

```python
from fpdf import FPDF

pdf = FPDF()
pdf.add_page()
pdf.set_font('Arial', size=12)
pdf.cell(200, 10, txt='Report Title', ln=True, align='C')
pdf.multi_cell(0, 10, txt='This is the body content...')
pdf.output('/path/to/output.pdf')
```

Always use absolute paths. Verify the PDF was created before reporting success.
```

### 6.4 `file_reader/SKILL.md`

```markdown
---
name: file_reader
description: >
  Use this skill to read text-based files when user asks about file contents.
  Trigger for: .txt, .md, .json, .csv, .py, .log, .yaml, .yml, .xml, .html.
  Do NOT use this for .docx or .pdf (use docx/pdf skill instead).
trigger_keywords: [read file, 读取文件, 查看文件, file content, .txt, .md, .csv, .json]
---

# File Reader Skill

Use the built-in `read_text_file` tool to read plain text files.
For binary or formatted files, use `execute_python_code` with appropriate libraries.

## Guidelines

- Always verify the file path exists before reading
- For large files (>10MB), suggest chunking or using the RAG knowledge_ingest tool instead
- Summarize contents after reading rather than dumping raw text to the user
```

### 6.5 Skill 使用规则

- 每个 Skill 目录下必须有且仅有 `SKILL.md`
- `SKILL.md` 顶部 YAML front matter 必须包含 `name`, `description`, `trigger_keywords`
- `description` 中应明确写出触发关键词，帮助 Agent 判断何时加载该 Skill
- Agent 会自动解析 `active_skills/` 目录下的所有 `SKILL.md`，无需在 `agent.py` 中显式注册

---

## 7. RAG 知识库配置

本方案提供**双轨 RAG**：轻量本地版（已内置在 `agent.py` 中）和 企业级增强版（可选 MCP）。

### 7.1 轨道 A: 内置轻量 RAG (默认启用)

`DeepReadingRAG` 类已实现以下功能：

| 方法 | 功能 | 说明 |
|------|------|------|
| `ingest_text(file_path)` | 读取 txt/md/csv/py 等纯文本 | 自动按段落切分，chunk_size=500 |
| `ingest_pdf(file_path)` | 提取 PDF 文本并切分 | 优先 `pdfplumber`，回退 `PyPDF2` |
| `retrieve(query, top_k)` | 关键词 + 位置加权检索 | 返回前 top_k 个相关 chunk |

**检索评分逻辑**:
- 关键词命中数 = 基础分
- 关键词出现在 chunk 前 100 字符内 = +2 加权
- 按总分排序，取前 `top_k` 个

> **注意**: 这是轻量实现，生产环境建议替换为 `QdrantStore` + `OpenAITextEmbedding` 的完整向量检索。

### 7.2 轨道 B: RAGFlow MCP (可选增强)

如果你的文档体量巨大、格式复杂（扫描件 PDF、Excel、PPT 混排），或需要 **GraphRAG / RAPTOR**：

1. 部署 RAGFlow 服务：`https://github.com/infiniflow/ragflow`
2. 安装 MCP 适配器：`pip install ragflow-mcp`
3. 在 `mcp_config.json` 中配置 `ragflow` 节（见第 5 节）
4. 提供的工具: `ragflow_upload_document_tool`, `ragflow_parse_document_sync_tool`, `ragflow_retrieval_tool`

---

## 8. 启动与运行

### 8.1 前置检查清单

- [ ] `agent.py` 已保存
- [ ] `mcp_config.json` 已创建且路径为绝对路径
- [ ] `active_skills/{docx,pdf,file_reader}/SKILL.md` 已创建
- [ ] `workspace/` 目录已创建
- [ ] `agent.py` 中 `model_configs` 已填入你的 LLM API Key
- [ ] Node.js >= 18 且 `npx` 可用
- [ ] 依赖已安装: `python-docx fpdf2 pdfplumber PyPDF2`

### 8.2 启动命令

```bash
cd my-agent-project
python agent.py
```

### 8.3 首次启动预期输出

```
Detected AgentScope version: 1.0.x
  agentscope.service module: Not found
  agentscope.tool module:    Available (v1.0+ API)

[OK] You are using AgentScope v1.0+. The script should work.
============================================================
[OK] MCP servers registered via toolkit.add_mcp_servers

[Registered Tools]
  - execute_python_code: Execute Python code in an inter...
  - execute_shell_command: Execute shell command and retur...
  - read_text_file: Read content from a text file...
  - write_text_file: Write content to a text file...
  - knowledge_ingest: Ingest a document (txt/md/pdf) into...
  - knowledge_retrieve: Retrieve relevant document chunks b...

[OK] Single-core self-critique agent initialized successfully!
============================================================

Agent is ready. Type your request below (or 'quit' to exit):

[User]
```

---

## 9. 使用示例

### 9.1 示例 1: 深度阅读并生成 Word 报告

```
[User] 请阅读 workspace/input/report.pdf，深度理解其核心观点，生成一份带目录和页眉的 Word 总结报告，保存到 workspace/output/summary.docx
```

**Agent 执行流程预期**:
1. **自我审查 - CHECK**: 确认用户需求 = 读取 PDF + 深度理解 + 生成 docx + 指定路径
2. 调用 `knowledge_ingest` 读取 PDF 并切分入库
3. 调用 `knowledge_retrieve` 检索关键观点（多次调用以确保覆盖全面）
4. **自我审查 - CRITIQUE**: "我是否已经覆盖了所有章节？是否有遗漏的数据点？"
5. 调用 `execute_python_code` 使用 `python-docx` 生成带 Heading 1/2/3 的文档，设置页眉
6. **自我审查 - REVISE**: 检查页眉是否正确、目录是否完整
7. 使用 `filesystem` MCP 工具确认文件已保存
8. 向用户报告完成

### 9.2 示例 2: 批量文件操作与 PDF 生成

```
[User] 将 workspace/input/ 下所有 .txt 文件合并成一个 PDF 文档，保存到 workspace/output/merged.pdf
```

**Agent 执行流程预期**:
1. 调用 `filesystem` MCP `list_directory` 列出 `workspace/input/`
2. 使用 `read_text_file` 或 `execute_python_code` 读取所有 .txt
3. 调用 `execute_python_code` 使用 `fpdf2` 生成 PDF
4. **自我审查**: 检查是否有遗漏文件、编码是否正确
5. 报告完成状态

### 9.3 示例 3: 复杂推理任务（Sequential Thinking）

```
[User] 分析 workspace/input/data.csv 中的销售趋势，找出异常月份并给出假设
```

**Agent 执行流程预期**:
1. 调用 `filesystem` 读取 CSV
2. 调用 `execute_python_code` 做数据分析（pandas）
3. 调用 `sequentialthinking` MCP 进行结构化推理:
   - 分支 1: 季节性因素
   - 分支 2: 供应链中断
   - 分支 3: 数据采集错误
4. **自我审查**: 验证每个假设的证据强度
5. 综合输出分析结论

---

## 10. 版本兼容性说明

AgentScope 经历了从 v0.1.x 到 v1.0+ 的重大 API 重构。以下是新旧版本对照表：

| 功能 | v0.1.x (旧版) | v1.0+ (新版，本指南使用) |
|------|--------------|------------------------|
| **Toolkit 导入** | `from agentscope.service import ServiceToolkit` | `from agentscope.tool import Toolkit` |
| **注册工具** | `toolkit.add(tool_func)` | `toolkit.register_tool_function(tool_func)` |
| **注册 MCP** | `toolkit.register(mcp_tool)` | `toolkit.add_mcp_servers(configs)` |
| **Agent 参数** | `service_toolkit=toolkit` | `toolkit=toolkit` |
| **RAG 模块** | `agentscope.rag` (结构较简单) | `agentscope.rag` + `agentscope.tool` 整合 |
| **命令行** | `as_server`, `as_studio` | `agentscope serve`, `agentscope studio` |

### 10.1 如果你安装的是 v0.1.x

请将 `agent.py` 中的导入和调用替换为：

```python
# 替换导入
from agentscope.service import ServiceToolkit

# 替换构造
toolkit = ServiceToolkit()
toolkit.add(execute_python_code)
toolkit.add(execute_shell_command)
# ... 以此类推

# 替换 Agent 参数
agent = ReActAgent(
    # ... 其他参数
    service_toolkit=toolkit,  # 旧参数名
)
```

### 10.2 版本检测脚本

运行 `agent.py` 时会自动打印版本检测信息。你也可以单独检测：

```python
import agentscope
print(agentscope.__version__)
```

---

## 11. 常见问题排查

### Q1: `ModuleNotFoundError: No module named 'agentscope.service'`

**原因**: 你安装的是 AgentScope v1.0+，但代码使用了旧版导入路径。

**解决**: 使用本指南提供的 `agent.py`，导入路径为 `from agentscope.tool import Toolkit`。

### Q2: `AttributeError: 'Toolkit' object has no attribute 'add_mcp_servers'`

**原因**: 你的 AgentScope 版本可能较老，尚未支持 MCP 集成。

**解决**:
- 方案 A: 升级 AgentScope: `pip install --upgrade agentscope`
- 方案 B: 如果升级后仍不支持，MCP 工具需要手动封装为 Python 函数后通过 `register_tool_function` 注册

### Q3: MCP filesystem 报错 `outside allowed directory`

**原因**: `mcp_config.json` 中的 `filesystem` 参数使用了相对路径或路径不匹配。

**解决**: 将 `<allowed-dir>` 改为**绝对路径**，例如 `/home/username/my-agent-project/workspace`。

### Q4: `python-docx` 或 `fpdf2` 报字体/编码错误

**原因**: 生成中文文档时缺少中文字体支持。

**解决**:
- 对于 `python-docx`: 默认支持中文，如遇问题确保保存时 `encoding='utf-8'`
- 对于 `fpdf2`: 需要下载 TTF 字体文件（如 `fireflysung.ttf`、`msyh.ttf`）放到 `workspace/` 下，然后在代码中 `pdf.add_font('fireflysung', '', 'fireflysung.ttf', uni=True)`

### Q5: RAG 检索返回 "No relevant documents found"

**原因**: 查询关键词与文档内容不匹配，或文档尚未 ingest。

**解决**:
1. 先执行 `knowledge_ingest` 将文档入库
2. 使用更具体的查询词（避免过于宽泛）
3. 检查 `top_k` 参数是否过小
4. 如需更精准语义检索，升级到 Qdrant + Embedding 方案

### Q6: ReActAgent 陷入循环或调用次数过多

**原因**: 任务过于复杂或自我审查指令导致反复修订。

**解决**: 调整 `max_iters` 参数（默认 20），或在 System Prompt 中增加明确的终止条件：

```python
SELF_CRITIQUE_PROMPT += "\nStop the review loop after at most 2 iterations."
```

---

## 附录 A: 完整文件清单

| 文件 | 路径 | 说明 |
|------|------|------|
| 核心脚本 | `my-agent-project/agent.py` | AgentScope 单核智能体主程序 |
| MCP 配置 | `my-agent-project/mcp_config.json` | MCP Server 启动配置 |
| Word 技能 | `my-agent-project/active_skills/docx/SKILL.md` | .docx 生成 Skill 指令 |
| PDF 技能 | `my-agent-project/active_skills/pdf/SKILL.md` | PDF 生成 Skill 指令 |
| 文件读取技能 | `my-agent-project/active_skills/file_reader/SKILL.md` | 文本文件读取 Skill 指令 |
| 工作目录 | `my-agent-project/workspace/` | Agent 可操作的数据目录 |

---

## 附录 B: 扩展建议

1. **向量数据库升级**: 将 `DeepReadingRAG` 替换为 `QdrantStore` + `OpenAITextEmbedding`，实现真正的语义向量检索
2. **多 Skill 扩展**: 可添加 `excel` (openpyxl)、`pptx` (python-pptx)、`web_search` (DuckDuckGo) 等 Skill
3. **记忆持久化**: 将 `InMemoryMemory` 替换为 `DiskMemory` 或数据库后端，实现跨会话记忆
4. **日志与监控**: 在 `agent.py` 中添加 `agentscope.msghub` 或自定义回调，记录每次 Tool Call 的输入输出

---

> **文档版本**: v1.0 | **最后更新**: 2026-05-04
>
> 如有问题，请检查 `agent.py` 启动时的版本检测输出，确认你的 AgentScope 版本与本指南匹配。
