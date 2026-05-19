"""
Agent 服务层 —— 为前端（Gradio/Chainlit）提供可复用的智能体生命周期管理。

将 agent.py 中的 agent 构建逻辑抽取为 AgentService 类，
供 app.py 等前端入口调用，无需进入交互式 input() 循环。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any, Optional

# ═══════════════════════════════════════════════════════════════════════════════
# 导入配置
# ═══════════════════════════════════════════════════════════════════════════════
from config import (
    MODEL_CONFIGS,
    PROJECT_ROOT,
    WORKSPACE_DIR,
    MCP_CONFIG_PATH,
    SKILLS_DIR,
    AGENT_NAME,
    MAX_ITERS,
    COMPRESSION_ENABLE,
    COMPRESSION_TRIGGER_THRESHOLD,
    COMPRESSION_KEEP_RECENT,
    STREAM_ENABLED,
    MAX_RETRIES,
    RETRY_BACKOFF_BASE,
    RETRYABLE_STATUSES,
    MEMORY_FILE,
)

# ═══════════════════════════════════════════════════════════════════════════════
# AgentScope 版本检测（与 agent.py 一致，保持独立）
# ═══════════════════════════════════════════════════════════════════════════════

try:
    import agentscope
except ImportError as _e:
    print("[致命错误] 无法导入 agentscope。请确认已安装:")
    print("    pip install agentscope")
    raise SystemExit(1) from _e

_API_VERSION: Optional[str] = None
_ToolkitClass: Any = None
_register_tool: Any = None
_agent_toolkit_kwarg: Optional[str] = None

try:
    from agentscope.tool import Toolkit as _ToolkitClass
    from agentscope.tool import (
        execute_python_code,
        execute_shell_command,
        view_text_file,
        write_text_file,
    )

    def read_text_file(file_path: str, ranges: "list[int] | None" = None):
        """Read content from a text file. Optional ranges=[start, end] (1-based, inclusive)."""
        return view_text_file(file_path, ranges)

    _API_VERSION = "v1.0+"
    _ToolkitClass = _ToolkitClass
    _register_tool = lambda tk, fn: tk.register_tool_function(fn)
    _agent_toolkit_kwarg = "toolkit"
except ImportError:
    try:
        from agentscope.service import ServiceToolkit as _ToolkitClass
        from agentscope.service import (
            execute_python_code,
            execute_shell_command,
            read_text_file,
            write_text_file,
        )

        _API_VERSION = "v0.1.x"
        _ToolkitClass = _ToolkitClass
        _register_tool = lambda tk, fn: tk.add(fn)
        _agent_toolkit_kwarg = "service_toolkit"
    except ImportError as _e2:
        print("[致命错误] 无法识别 AgentScope API。请升级或重新安装:")
        print("    pip install --upgrade agentscope")
        raise SystemExit(1) from _e2

from agentscope.agent import ReActAgent
from agentscope.formatter import OpenAIChatFormatter
from agentscope.memory import InMemoryMemory
from agentscope.message import Msg

if _API_VERSION == "v1.0+":
    from agentscope.model import OpenAIChatModel
    from agentscope.token import OpenAITokenCounter
    from agentscope.mcp import StdIOStatefulClient

# ═══════════════════════════════════════════════════════════════════════════════
# 导入共享组件
# ═══════════════════════════════════════════════════════════════════════════════
from agent import DeepReadingRAG, SELF_CRITIQUE_PROMPT
from memory_backed import FileBackedMemory
from session_manager import init_session_dir, SessionLogger


# ═══════════════════════════════════════════════════════════════════════════════
# AgentService —— 智能体生命周期管理
# ═══════════════════════════════════════════════════════════════════════════════


class AgentService:
    """单例服务，封装一个 ReActAgent 从初始化到销毁的完整生命周期。"""

    def __init__(self) -> None:
        self.agent: Optional[ReActAgent] = None
        self.toolkit: Any = None
        self.rag: Optional[DeepReadingRAG] = None
        self.mcp_clients: list[Any] = []
        self.session_logger: Optional[SessionLogger] = None
        self._initialized: bool = False
        self._init_status: str = "未初始化"

    async def initialize(self) -> str:
        """初始化智能体：构建工具集、注册 MCP、创建 ReActAgent。

        Returns:
            状态消息字符串。
        """
        # 如果已经初始化，先清理旧连接
        if self._initialized:
            await self.cleanup()
            self._initialized = False

        status_lines: list[str] = []

        # 准备工作目录和会话目录
        os.makedirs(WORKSPACE_DIR, exist_ok=True)
        init_session_dir(PROJECT_ROOT)
        self.session_logger = SessionLogger()
        status_lines.append(f"[OK] 会话已启动: {self.session_logger.session_id}")

        # AgentScope 全局初始化
        if not MODEL_CONFIGS:
            return "[致命错误] MODEL_CONFIGS 为空。请编辑 config.py 配置模型。"

        if _API_VERSION == "v1.0+":
            agentscope.init()
        else:
            agentscope.init(model_configs=MODEL_CONFIGS)
        status_lines.append(f"[OK] AgentScope 初始化完成（API: {_API_VERSION}）")

        # 构建 Toolkit
        self.toolkit = _ToolkitClass()
        _register_tool(self.toolkit, execute_python_code)
        _register_tool(self.toolkit, execute_shell_command)
        _register_tool(self.toolkit, read_text_file)
        _register_tool(self.toolkit, write_text_file)

        # 注册 MCP Servers
        self.mcp_clients = []
        if os.path.exists(MCP_CONFIG_PATH):
            with open(MCP_CONFIG_PATH, "r", encoding="utf-8") as f:
                mcp_configs = json.load(f)
            try:
                if _API_VERSION == "v1.0+":
                    servers = mcp_configs.get("mcpServers", {})
                    for name, cfg in servers.items():
                        client = StdIOStatefulClient(
                            name=name,
                            command=cfg["command"],
                            args=cfg.get("args"),
                            env=cfg.get("env"),
                        )
                        await client.connect()
                        await self.toolkit.register_mcp_client(
                            mcp_client=client,
                            namesake_strategy="skip",
                        )
                        self.mcp_clients.append(client)
                        status_lines.append(f"[OK] MCP 服务 '{name}' 已注册")
                else:
                    status_lines.append("[WARN] 当前版本不支持原生 MCP，请升级 AgentScope")
            except Exception as e:
                status_lines.append(f"[WARN] MCP 注册失败: {e}")
        else:
            status_lines.append(f"[WARN] 未找到 MCP 配置文件: {MCP_CONFIG_PATH}")

        # 注册 RAG 知识库工具
        self.rag = DeepReadingRAG()

        def knowledge_ingest(file_path: str) -> str:
            if file_path.lower().endswith(".pdf"):
                return self.rag.ingest_pdf(file_path)
            return self.rag.ingest_text(file_path)

        def knowledge_retrieve(query: str, top_k: int = 5) -> str:
            return self.rag.retrieve(query, top_k)

        _register_tool(self.toolkit, knowledge_ingest)
        _register_tool(self.toolkit, knowledge_retrieve)

        # 扫描技能
        if os.path.isdir(SKILLS_DIR):
            skills = [
                d
                for d in os.listdir(SKILLS_DIR)
                if os.path.isdir(os.path.join(SKILLS_DIR, d))
                and os.path.isfile(os.path.join(SKILLS_DIR, d, "SKILL.md"))
            ]
            if skills:
                status_lines.append(f"[已发现 {len(skills)} 个技能] {', '.join(sorted(skills))}")
            else:
                status_lines.append("[WARN] 未找到有效技能子目录")
        else:
            status_lines.append(f"[WARN] 技能目录不存在: {SKILLS_DIR}")

        # 实例化 ReActAgent
        agent_kwargs: dict[str, Any] = {
            "name": AGENT_NAME,
            "sys_prompt": SELF_CRITIQUE_PROMPT,
            "memory": (
                FileBackedMemory(MEMORY_FILE)
                if MEMORY_FILE
                else InMemoryMemory()
            ),
            "max_iters": MAX_ITERS,
        }

        if _API_VERSION == "v1.0+":
            model_cfg = MODEL_CONFIGS[0]
            _client_kwargs: dict[str, Any] = {}
            if model_cfg.get("base_url"):
                _client_kwargs["base_url"] = model_cfg["base_url"]
            _generate_kwargs: dict[str, Any] = {
                "temperature": model_cfg.get("temperature", 0.7),
                "max_tokens": model_cfg.get("max_tokens", 8192),
            }
            if STREAM_ENABLED:
                _generate_kwargs["stream"] = True
                _generate_kwargs["stream_options"] = {"include_usage": True}
            model = OpenAIChatModel(
                model_name=model_cfg["model_name"],
                api_key=model_cfg.get("api_key") or None,
                client_kwargs=_client_kwargs if _client_kwargs else None,
                generate_kwargs=_generate_kwargs,
            )
            formatter = OpenAIChatFormatter(
                max_tokens=model_cfg.get("max_tokens")
            )
            agent_kwargs["model"] = model
            agent_kwargs["formatter"] = formatter
        else:
            agent_kwargs["model_config_name"] = MODEL_CONFIGS[0]["config_name"]
            agent_kwargs["formatter"] = OpenAIChatFormatter()

        agent_kwargs[_agent_toolkit_kwarg] = self.toolkit

        # 可选：记忆压缩
        if COMPRESSION_ENABLE and _API_VERSION == "v1.0+":
            try:
                agent_kwargs["compression_config"] = ReActAgent.CompressionConfig(
                    enable=True,
                    agent_token_counter=OpenAITokenCounter(
                        model_name=MODEL_CONFIGS[0]["model_name"]
                    ),
                    trigger_threshold=COMPRESSION_TRIGGER_THRESHOLD,
                    keep_recent=COMPRESSION_KEEP_RECENT,
                )
            except Exception:
                status_lines.append("[WARN] 当前版本不支持 CompressionConfig")

        self.agent = ReActAgent(**agent_kwargs)
        self._initialized = True
        status_lines.append(f"[OK] 智能体 '{AGENT_NAME}' 初始化成功！")

        self._init_status = "\n".join(status_lines)
        return self._init_status

    async def chat(self, message: str) -> str:
        """向智能体发送消息并获取回复。

        Args:
            message: 用户输入的文本。

        Returns:
            智能体的回复文本。
        """
        if not self._initialized or self.agent is None:
            return "[错误] 智能体尚未初始化，请先调用 initialize()。"

        if self.session_logger:
            self.session_logger.log_turn("user", message)

        msg = Msg(name="user", role="user", content=message)

        try:
            response = await self._call_agent_with_retry(self.agent, msg)
        except Exception as e:
            error_msg = f"[错误] 智能体调用失败: {e}"
            if self.session_logger:
                self.session_logger.log_turn("assistant", error_msg)
            return error_msg

        response_text = (
            response.content if hasattr(response, "content") else str(response)
        )

        if self.session_logger:
            self.session_logger.log_turn("assistant", response_text)

        return response_text

    async def cleanup(self) -> None:
        """关闭所有 MCP 连接，释放资源。"""
        for client in self.mcp_clients:
            try:
                if getattr(client, "is_connected", False):
                    await client.close()
            except Exception:
                pass
        self.mcp_clients.clear()

    def is_ready(self) -> bool:
        """返回智能体是否已完成初始化。"""
        return self._initialized

    def get_init_status(self) -> str:
        """返回初始化状态日志。"""
        return self._init_status

    # ── 内部工具方法 ──

    @staticmethod
    async def _call_agent_with_retry(
        agent: ReActAgent,
        msg: Msg,
        max_retries: int = MAX_RETRIES,
        backoff_base: float = RETRY_BACKOFF_BASE,
    ) -> Msg:
        """带指数退避重试的 agent 调用。"""
        last_exc: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                return await agent(msg)
            except Exception as exc:
                last_exc = exc
                if attempt == max_retries:
                    break
                status = getattr(exc, "status_code", None)
                if status is not None and status not in RETRYABLE_STATUSES:
                    raise
                wait = backoff_base**attempt
                print(
                    f"\n[WARN] Agent 调用失败 (尝试 {attempt + 1}/{max_retries + 1})，"
                    f"{wait:.1f}s 后重试: {exc}"
                )
                await asyncio.sleep(wait)
        raise last_exc  # type: ignore[misc]


# ═══════════════════════════════════════════════════════════════════════════════
# 单例
# ═══════════════════════════════════════════════════════════════════════════════

agent_service = AgentService()
