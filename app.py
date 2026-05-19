"""
Gradio 前端 —— 为 AgentScope 单核自我审查智能体提供可视化操作页面。

启动方式:
    python app.py

功能标签页:
    1. 对话 —— 与智能体交互的核心聊天界面
    2. 历史记录 —— 浏览和查看过往会话
    3. 文件导入 —— 上传文档到 RAG 知识库
    4. 技能管理 —— 查看和导入技能 SKILL.md
"""

from __future__ import annotations

import datetime
import os
import re
import shutil
import traceback
from pathlib import Path
from typing import Any, Optional

import gradio as gr

from agent_service import agent_service
from config import PROJECT_ROOT, WORKSPACE_DIR, SKILLS_DIR
from session_manager import (
    SESSION_DIR,
    list_sessions,
    load_session,
    load_session_as_conversation,
)

# ═══════════════════════════════════════════════════════════════════════════════
# 辅助函数
# ═══════════════════════════════════════════════════════════════════════════════


def _parse_yaml_front_matter(text: str) -> dict[str, Any]:
    """简单解析 YAML front matter（避免依赖 PyYAML）。"""
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if not m:
        return {}
    result: dict[str, Any] = {}
    current_key: Optional[str] = None
    for line in m.group(1).split("\n"):
        kv = re.match(r"^(\w[\w_]*):\s*(.*)", line)
        if kv:
            current_key = kv.group(1)
            val = kv.group(2).strip()
            # 处理列表: [a, b, c]
            if val.startswith("[") and val.endswith("]"):
                inner = val[1:-1]
                result[current_key] = [
                    v.strip().strip("'").strip('"')
                    for v in inner.split(",")
                    if v.strip()
                ]
            else:
                result[current_key] = val.strip("'").strip('"')
        elif current_key and line.startswith(("  ", "\t")):
            # 续行（description 跨多行）
            existing = result.get(current_key, "")
            result[current_key] = (existing + " " + line.strip()).strip()
    return result


def extract_docx_text(file_path: str) -> str:
    """从 .docx 文件中提取纯文本。"""
    try:
        from docx import Document

        doc = Document(file_path)
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n\n".join(paragraphs)
    except ImportError:
        raise ImportError("需要 python-docx 库: pip install python-docx")
    except Exception as e:
        raise RuntimeError(f"DOCX 解析失败: {e}") from e


def extract_pptx_text(file_path: str) -> str:
    """从 .pptx 文件中提取纯文本（需要 python-pptx）。"""
    try:
        from pptx import Presentation

        prs = Presentation(file_path)
        all_text: list[str] = []
        for i, slide in enumerate(prs.slides, 1):
            slide_text: list[str] = [f"--- 幻灯片 {i} ---"]
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        t = para.text.strip()
                        if t:
                            slide_text.append(t)
            if len(slide_text) > 1:
                all_text.append("\n".join(slide_text))
        return "\n\n".join(all_text)
    except ImportError:
        raise ImportError(
            "需要 python-pptx 库: pip install python-pptx。"
            "  PPT 导入暂不可用。"
        )
    except Exception as e:
        raise RuntimeError(f"PPTX 解析失败: {e}") from e


def list_skills_info() -> list[dict[str, Any]]:
    """列出所有技能及其元数据。"""
    skills: list[dict[str, Any]] = []
    if not os.path.isdir(SKILLS_DIR):
        return skills
    for name in sorted(os.listdir(SKILLS_DIR)):
        skill_dir = os.path.join(SKILLS_DIR, name)
        md_path = os.path.join(skill_dir, "SKILL.md")
        if not os.path.isdir(skill_dir) or not os.path.isfile(md_path):
            continue
        try:
            with open(md_path, "r", encoding="utf-8") as f:
                content = f.read()
            meta = _parse_yaml_front_matter(content)
            skills.append(
                {
                    "name": meta.get("name", name),
                    "folder": name,
                    "description": meta.get("description", "(无描述)"),
                    "keywords": meta.get("trigger_keywords", []),
                }
            )
        except Exception:
            skills.append(
                {
                    "name": name,
                    "folder": name,
                    "description": "(读取失败)",
                    "keywords": [],
                }
            )
    return skills


def get_session_choices() -> list[tuple[str, str]]:
    """获取历史会话列表，格式 [(label, id), ...] 用于 dropdown。"""
    if not SESSION_DIR or not os.path.isdir(SESSION_DIR):
        return [("无会话目录", "")]
    files = sorted(
        [f for f in os.listdir(SESSION_DIR) if f.endswith(".jsonl")],
        reverse=True,
    )
    if not files:
        return [("暂无历史会话", "")]
    choices: list[tuple[str, str]] = []
    for f in files[:50]:  # 最多显示 50 条
        sid = f.replace("session_", "").replace(".jsonl", "")
        # 解析时间戳部分 (YYYYMMDD_HHMMSS_xxxxxx)
        try:
            date_part = sid[:8]  # YYYYMMDD
            time_part = sid[9:15]  # HHMMSS
            label = f"{date_part[:4]}-{date_part[4:6]}-{date_part[6:8]} {time_part[:2]}:{time_part[2:4]}:{time_part[4:6]}"
        except IndexError:
            label = sid
        choices.append((label, sid))
    return choices


# ═══════════════════════════════════════════════════════════════════════════════
# 事件处理函数
# ═══════════════════════════════════════════════════════════════════════════════


async def on_page_load() -> str:
    """页面加载时初始化智能体。"""
    try:
        status = await agent_service.initialize()
        return status
    except Exception as e:
        return f"[致命错误] 初始化失败:\n{traceback.format_exc()}"


async def chat_handler(message: str, history: list[dict]) -> str:
    """处理用户聊天消息，调用智能体并返回回复。"""
    if not message or not message.strip():
        return "请输入内容。"
    if not agent_service.is_ready():
        return "⚠️ 智能体尚未初始化完成，请等待系统状态显示 [OK] 后再发送消息。"
    try:
        response = await agent_service.chat(message.strip())
        return response
    except Exception as e:
        return f"❌ 调用失败: {e}"


async def clear_memory_handler() -> str:
    """清除持久化记忆并重新初始化智能体。"""
    try:
        # 删除记忆文件
        from config import MEMORY_FILE

        if MEMORY_FILE and os.path.exists(MEMORY_FILE):
            os.remove(MEMORY_FILE)
        # 重新初始化
        status = await agent_service.initialize()
        return f"[已清除记忆]\n{status}"
    except Exception as e:
        return f"[错误] 重置失败: {e}"


# ── 历史记录标签页 ──


def refresh_session_list() -> gr.Dropdown:
    """刷新会话下拉列表。"""
    choices = get_session_choices()
    return gr.Dropdown(choices=choices, value=None)


def on_session_select(session_id: str) -> str:
    """选中会话后加载并显示对话内容。"""
    if not session_id:
        return "请选择一个会话。"
    result = load_session_as_conversation(session_id)
    if result is None:
        return f"会话 {session_id} 不存在。"
    return result


# ── 文件导入标签页 ──


def on_file_import(file_path: Optional[str]) -> str:
    """将上传的文件导入 RAG 知识库。"""
    if not file_path:
        return "请先上传一个文件。"

    if not agent_service.is_ready() or agent_service.rag is None:
        return "⚠️ 智能体尚未初始化，无法导入文件。"

    fpath = Path(file_path)
    ext = fpath.suffix.lower()
    target_path = os.path.join(WORKSPACE_DIR, fpath.name)

    try:
        if ext == ".pdf":
            # PDF：直接使用 RAG 的 ingest_pdf
            shutil.copy(file_path, target_path)
            result = agent_service.rag.ingest_pdf(target_path)
            return f"✅ PDF 导入完成\n{result}"

        elif ext in {".txt", ".md", ".py", ".json", ".yaml", ".yml", ".xml", ".html",
                      ".csv", ".log"}:
            # 纯文本：直接 ingest
            shutil.copy(file_path, target_path)
            result = agent_service.rag.ingest_text(target_path)
            return f"✅ 文本文件导入完成\n{result}"

        elif ext == ".docx":
            # DOCX：提取文本，写入临时 txt 文件，再 ingest
            text = extract_docx_text(file_path)
            txt_name = fpath.stem + "_extracted.txt"
            txt_path = os.path.join(WORKSPACE_DIR, txt_name)
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(text)
            result = agent_service.rag.ingest_text(txt_path)
            return (
                f"✅ DOCX 导入完成（已提取 {len(text)} 字符文本）\n{result}"
            )

        elif ext in {".ppt", ".pptx"}:
            # PPTX：尝试提取文本
            try:
                text = extract_pptx_text(file_path)
            except ImportError as e:
                return f"⚠️ {e}"
            txt_name = fpath.stem + "_extracted.txt"
            txt_path = os.path.join(WORKSPACE_DIR, txt_name)
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(text)
            result = agent_service.rag.ingest_text(txt_path)
            return (
                f"✅ PPTX 导入完成（已提取 {len(text)} 字符文本）\n{result}"
            )

        elif ext in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg"}:
            return (
                "⚠️ 图片文件不受支持。\n\n"
                "后端 RAG 为纯文本知识库，不具备 OCR / 图像识别能力。\n"
                "如需图片理解能力，需集成视觉模型（如 GPT-4V）"
                "或 OCR 引擎（如 pytesseract）。"
            )

        else:
            return f"⚠️ 不支持的文件类型: {ext}"

    except Exception as e:
        return f"❌ 导入失败: {traceback.format_exc()}"


def get_rag_documents() -> str:
    """获取已导入知识库的文档列表。"""
    if agent_service.rag is None:
        return "知识库尚未初始化。"
    docs = agent_service.rag.documents
    if not docs:
        return "知识库为空，尚未导入任何文档。"

    # 按来源去重统计
    sources: dict[str, int] = {}
    for doc in docs:
        src = doc.get("source", "未知")
        sources[src] = sources.get(src, 0) + 1

    lines = [f"共 {len(docs)} 个文本片段，来自 {len(sources)} 个文档：\n"]
    for src, count in sources.items():
        fname = os.path.basename(src)
        lines.append(f"  - {fname} ({count} 片段)")
    return "\n".join(lines)


# ── 技能管理标签页 ──


def refresh_skills_list() -> str:
    """刷新并显示技能列表。"""
    skills = list_skills_info()
    if not skills:
        return "暂无已安装的技能。"

    lines = [f"共 {len(skills)} 个技能：\n"]
    for s in skills:
        kw_str = ", ".join(s["keywords"][:5]) if s["keywords"] else "无"
        lines.append(f"### {s['name']} (`{s['folder']}/`)")
        lines.append(f"{s['description']}")
        lines.append(f"触发关键词: {kw_str}")
        lines.append("")
    return "\n".join(lines)


def on_skill_import(skill_name: str, skill_md_file: Optional[str]) -> str:
    """导入新技能：创建 skills/<name>/SKILL.md。"""
    if not skill_name or not skill_name.strip():
        return "⚠️ 请输入技能名称（将作为文件夹名）。"

    name = skill_name.strip()
    # 安全检查：只允许字母、数字、下划线、连字符
    if not re.match(r"^[a-zA-Z0-9_\-]+$", name):
        return "⚠️ 技能名称只能包含字母、数字、下划线和连字符。"

    skill_dir = os.path.join(SKILLS_DIR, name)
    if os.path.exists(skill_dir):
        return f"⚠️ 技能 '{name}' 已存在。如需更新，请直接修改 skills/{name}/SKILL.md。"

    if skill_md_file is None:
        return "⚠️ 请上传 SKILL.md 文件。"

    try:
        # 读取上传的 SKILL.md
        with open(skill_md_file, "r", encoding="utf-8") as f:
            content = f.read()

        # 验证 front matter
        meta = _parse_yaml_front_matter(content)
        if not meta:
            return (
                "⚠️ SKILL.md 缺少有效的 YAML front matter。\n\n"
                "格式要求:\n```\n---\nname: skill_name\ndescription: ...\n"
                "trigger_keywords: [kw1, kw2]\n---\n# 技能内容...\n```"
            )
        if "name" not in meta:
            return "⚠️ SKILL.md 的 front matter 缺少 'name' 字段。"

        # 创建技能目录和文件
        os.makedirs(skill_dir, exist_ok=True)
        target_path = os.path.join(skill_dir, "SKILL.md")
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(content)

        return (
            f"✅ 技能 '{meta['name']}' 已成功导入！\n\n"
            f"位置: skills/{name}/SKILL.md\n"
            f"描述: {meta.get('description', '无')}\n"
            f"触发词: {meta.get('trigger_keywords', [])}\n\n"
            f"⚠️ 技能需要重启智能体后才能生效。"
        )
    except Exception as e:
        return f"❌ 导入失败: {traceback.format_exc()}"


# ═══════════════════════════════════════════════════════════════════════════════
# 构建 Gradio 界面
# ═══════════════════════════════════════════════════════════════════════════════

CSS = """
footer {visibility: hidden}
.system-status textarea { font-family: monospace; font-size: 13px; }
"""

THEME = gr.themes.Soft(
    primary_hue="blue",
    secondary_hue="slate",
    neutral_hue="slate",
)


with gr.Blocks(title="AgentScope 智能体") as demo:
    gr.Markdown(
        "# 🤖 AgentScope 单核自我审查智能体\n"
        "文档生成 · 深度阅读 · 文件操作 · 技能扩展"
    )

    # ── 全局状态栏 ──
    status_box = gr.Textbox(
        label="系统状态",
        value="正在初始化...",
        interactive=False,
        lines=8,
        max_lines=12,
        elem_classes=["system-status"],
    )

    with gr.Tabs() as tabs:
        # ═════════════════════════════════════════════════════════════════════
        # 标签页 1：对话
        # ═════════════════════════════════════════════════════════════════════
        with gr.TabItem("💬 对话"):
            with gr.Row():
                with gr.Column(scale=4):
                    chat = gr.ChatInterface(
                        fn=chat_handler,
                        chatbot=gr.Chatbot(height=550),
                        textbox=gr.Textbox(
                            placeholder="输入您的问题或任务...",
                            lines=3,
                            max_lines=10,
                        ),
                        examples=[
                            "你好，请介绍一下你自己的能力",
                            "帮我写一份关于AI的简短报告",
                            "读取 workspace 目录下的文件列表",
                        ],
                        cache_examples=False,
                    )
                with gr.Column(scale=1):
                    gr.Markdown("### 操作")
                    clear_btn = gr.Button("🗑️ 清除对话记忆", variant="secondary")
                    clear_status = gr.Textbox(
                        label="操作结果", interactive=False, lines=3
                    )

                    gr.Markdown("---")
                    gr.Markdown(
                        "**提示**\n"
                        "- 智能体会先检查再修订\n"
                        "- 可生成 .docx / .pdf 文档\n"
                        "- 使用 RAG 进行深度阅读\n"
                        "- 支持文件系统和 Python 执行"
                    )

        # ═════════════════════════════════════════════════════════════════════
        # 标签页 2：历史记录
        # ═════════════════════════════════════════════════════════════════════
        with gr.TabItem("📜 历史记录"):
            with gr.Row():
                with gr.Column(scale=1):
                    refresh_btn = gr.Button("🔄 刷新列表", variant="primary")
                    session_dropdown = gr.Dropdown(
                        label="历史会话",
                        choices=get_session_choices(),
                        interactive=True,
                    )
                    gr.Markdown(
                        "*会话文件存储在 sessions/ 目录下。*\n"
                        "*选择会话即可查看对话内容。*"
                    )
                with gr.Column(scale=3):
                    session_content = gr.Textbox(
                        label="对话内容",
                        interactive=False,
                        lines=25,
                        max_lines=40,
                    )

        # ═════════════════════════════════════════════════════════════════════
        # 标签页 3：文件导入
        # ═════════════════════════════════════════════════════════════════════
        with gr.TabItem("📁 文件导入"):
            with gr.Row():
                with gr.Column(scale=1):
                    gr.Markdown("### 上传文档到知识库")
                    file_upload = gr.File(
                        label="选择文件",
                        file_types=[
                            ".pdf",
                            ".docx",
                            ".pptx",
                            ".ppt",
                            ".txt",
                            ".md",
                            ".csv",
                            ".json",
                            ".py",
                            ".yaml",
                            ".yml",
                            ".xml",
                            ".html",
                            ".log",
                        ],
                    )
                    import_btn = gr.Button("📥 导入知识库", variant="primary")
                    import_status = gr.Textbox(
                        label="导入状态", interactive=False, lines=5
                    )

                    gr.Markdown("---")
                    gr.Markdown(
                        "**支持的文件类型**\n"
                        "- ✅ PDF (pdfplumber/PyPDF2)\n"
                        "- ✅ DOCX (python-docx 提取文本)\n"
                        "- ✅ PPTX (python-pptx 提取文本)\n"
                        "- ✅ TXT / MD / CSV / JSON / 代码文件\n"
                        "- ❌ 图片 (需要额外视觉/OCR 支持)\n\n"
                        "*导入后，智能体可通过知识检索 (knowledge_retrieve) 查询相关内容。*"
                    )
                with gr.Column(scale=1):
                    gr.Markdown("### 已导入文档")
                    rag_docs = gr.Textbox(
                        label="知识库内容",
                        value="点击下方按钮刷新",
                        interactive=False,
                        lines=20,
                    )
                    refresh_rag_btn = gr.Button("🔄 刷新")

        # ═════════════════════════════════════════════════════════════════════
        # 标签页 4：技能管理
        # ═════════════════════════════════════════════════════════════════════
        with gr.TabItem("🛠 技能管理"):
            with gr.Row():
                with gr.Column(scale=1):
                    gr.Markdown("### 已安装技能")
                    skills_list = gr.Markdown(value=refresh_skills_list())
                    refresh_skills_btn = gr.Button("🔄 刷新")
                with gr.Column(scale=1):
                    gr.Markdown("### 导入新技能")
                    skill_name_input = gr.Textbox(
                        label="技能名称",
                        placeholder="例如: my_skill（字母/数字/下划线/连字符）",
                    )
                    skill_md_upload = gr.File(
                        label="SKILL.md 文件",
                        file_types=[".md"],
                    )
                    skill_import_btn = gr.Button(
                        "📥 导入技能", variant="primary"
                    )
                    skill_import_status = gr.Textbox(
                        label="导入结果", interactive=False, lines=8
                    )
                    gr.Markdown(
                        "**SKILL.md 格式要求**\n\n"
                        "```yaml\n"
                        "---\n"
                        "name: my_skill\n"
                        "description: 技能描述\n"
                        "trigger_keywords: [关键词1, 关键词2]\n"
                        "---\n"
                        "# 技能指令内容...\n"
                        "```\n\n"
                        "*导入后需重启智能体才能生效。*"
                    )

    # ═════════════════════════════════════════════════════════════════════
    # 事件绑定
    # ═════════════════════════════════════════════════════════════════════

    # 页面加载：初始化智能体
    demo.load(fn=on_page_load, outputs=status_box)

    # 清除记忆
    clear_btn.click(
        fn=clear_memory_handler, outputs=[clear_status]
    ).then(fn=lambda: "已重置", outputs=status_box)

    # 历史记录
    refresh_btn.click(fn=refresh_session_list, outputs=session_dropdown)
    session_dropdown.change(
        fn=on_session_select,
        inputs=session_dropdown,
        outputs=session_content,
    )

    # 文件导入
    import_btn.click(
        fn=on_file_import,
        inputs=file_upload,
        outputs=import_status,
    )
    refresh_rag_btn.click(fn=get_rag_documents, outputs=rag_docs)

    # 技能管理
    refresh_skills_btn.click(fn=refresh_skills_list, outputs=skills_list)
    skill_import_btn.click(
        fn=on_skill_import,
        inputs=[skill_name_input, skill_md_upload],
        outputs=skill_import_status,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 启动
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=" * 60)
    print("  AgentScope 智能体前端 (Gradio)")
    print("=" * 60)
    print(f"  项目目录: {PROJECT_ROOT}")
    print(f"  工作目录: {WORKSPACE_DIR}")
    print(f"  技能目录: {SKILLS_DIR}")
    print()
    demo.launch(
        server_name="127.0.0.1",
        server_port=7860,
        share=False,
        show_error=True,
        theme=THEME,
        css=CSS,
    )
