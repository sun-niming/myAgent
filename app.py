"""
AgentScope 智能体前端 (Chainlit)
极简实现，聚焦于可工作的对话功能。

启动:
    chainlit run app.py
或:
    python -m chainlit run app.py
"""

import asyncio
import os
from pathlib import Path

import chainlit as cl

from agent_service import agent_service
from config import WORKSPACE_DIR, SKILLS_DIR, PROJECT_ROOT
from session_manager import list_sessions, load_session_as_conversation

# ═══════════════════════════════════════════════════════════════
# 启动时初始化智能体
# ═══════════════════════════════════════════════════════════════


@cl.on_chat_start
async def on_chat_start() -> None:
    """聊天开始时初始化智能体。"""
    # 显示初始化状态
    msg = cl.Message(content="正在初始化智能体，请稍候...")
    await msg.send()

    try:
        if not agent_service.is_ready():
            status = await agent_service.initialize()
            msg.content = f"✅ 智能体已就绪\n\n```\n{status}\n```"
        else:
            msg.content = "✅ 智能体已就绪（复用已有实例）"
    except Exception as e:
        msg.content = f"❌ 初始化失败: {e}"
    await msg.update()

    # 将 skills 信息放入 session
    skills_info = _list_skills()
    if skills_info:
        await cl.Message(
            content=f"**已加载技能**: {skills_info}",
            author="System",
        ).send()


# ═══════════════════════════════════════════════════════════════
# 对话处理
# ═══════════════════════════════════════════════════════════════


@cl.on_message
async def on_message(message: cl.Message) -> None:
    """处理用户消息，调用智能体并返回回复。"""
    if not agent_service.is_ready():
        await cl.Message(
            content="⚠️ 智能体尚未就绪，请等待初始化完成。"
        ).send()
        return

    user_text = message.content.strip()
    if not user_text:
        return

    # 处理内置命令
    if user_text == "/sessions":
        await _show_sessions()
        return
    if user_text.startswith("/load"):
        parts = user_text.split(maxsplit=1)
        if len(parts) == 2:
            await _load_session(parts[1])
        else:
            await cl.Message(content="用法: `/load <session_id>`").send()
        return
    if user_text == "/help":
        await _show_help()
        return

    # 调用智能体
    reply_msg = cl.Message(content="")
    await reply_msg.send()

    try:
        response = await agent_service.chat(user_text)
        reply_msg.content = response
    except Exception as e:
        reply_msg.content = f"❌ 调用失败: {e}"

    await reply_msg.update()


# ═══════════════════════════════════════════════════════════════
# 文件上传处理
# ═══════════════════════════════════════════════════════════════


@cl.on_chat_resume
async def on_chat_resume(thread_id: str) -> None:
    """恢复历史会话。"""
    if not agent_service.is_ready():
        await agent_service.initialize()


# ═══════════════════════════════════════════════════════════════
# 辅助函数
# ═══════════════════════════════════════════════════════════════


def _list_skills() -> str:
    """列出已安装技能。"""
    if not os.path.isdir(SKILLS_DIR):
        return "无"
    names = [
        d
        for d in os.listdir(SKILLS_DIR)
        if os.path.isdir(os.path.join(SKILLS_DIR, d))
        and os.path.isfile(os.path.join(SKILLS_DIR, d, "SKILL.md"))
    ]
    return ", ".join(sorted(names)) if names else "无"


async def _show_sessions() -> None:
    """显示历史会话列表（使用 Chainlit 元素）。"""
    sessions_text = list_sessions()
    if not sessions_text or sessions_text == "会话目录不存在。" or sessions_text == "暂无历史会话。":
        await cl.Message(content="暂无历史会话。").send()
        return

    # 解析会话列表为 elements
    if SESSION_DIR and os.path.isdir(SESSION_DIR):
        files = sorted(
            [f for f in os.listdir(SESSION_DIR) if f.endswith(".jsonl")],
            reverse=True,
        )[:20]

        actions = []
        for f in files:
            sid = f.replace("session_", "").replace(".jsonl", "")
            actions.append(
                cl.Action(
                    name="load_session",
                    value=sid,
                    label=f"📜 {sid}",
                    description="点击加载此会话",
                )
            )

        await cl.Message(
            content="**历史会话** (点击加载):",
            actions=actions,
        ).send()


async def _load_session(session_id: str) -> None:
    """加载并显示历史会话。"""
    result = load_session_as_conversation(session_id)
    if result is None:
        await cl.Message(content=f"会话 {session_id} 不存在。").send()
        return

    # 截断过长内容
    if len(result) > 10000:
        result = result[:10000] + "\n\n... (内容过长，已截断)"

    await cl.Message(content=f"```\n{result}\n```").send()


async def _show_help() -> None:
    """显示帮助信息。"""
    help_text = """
**可用命令：**
- `/sessions` — 查看历史会话列表
- `/load <id>` — 加载指定会话
- `/help` — 显示此帮助

**功能说明：**
- 支持文档生成 (.docx, .pdf)
- 支持 RAG 深度阅读
- 支持文件系统操作
- 支持 Python 代码执行
- 上传文件可导入知识库
"""
    await cl.Message(content=help_text).send()


@cl.action_callback("load_session")
async def on_load_session_action(action: cl.Action) -> None:
    """处理会话加载 action 回调。"""
    session_id = action.value
    await _load_session(session_id)
    await action.remove()


# ═══════════════════════════════════════════════════════════════
# 设置
# ═══════════════════════════════════════════════════════════════

# Chainlit 配置通过 .chainlit/config.toml 或环境变量设置
# 这里设置默认值
os.environ.setdefault("CHAINLIT_HOST", "127.0.0.1")
os.environ.setdefault("CHAINLIT_PORT", "8000")
