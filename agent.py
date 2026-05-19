"""
AgentScope 单核自我审查智能体 —— 完整实现版

功能: .docx 写作、PDF 制作、指定目录文件操作、高文本阅读理解
架构: 单核 ReActAgent + 自我审查模式 + Skill 渐进加载 + 轻量 RAG

运行前请务必:
    1. 编辑 config.py 填写 API 凭证与模型参数
    2. 运行 python config_viewer.py 预览并检查配置
    3. 确认 mcp_config.json 已正确配置（尤其是 filesystem 的绝对路径）
    4. 确认 skills/ 下各子目录已放置 SKILL.md

启动命令:
    python agent.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from typing import Any

# ═══════════════════════════════════════════════════════════════════════════════
# 0. 导入配置（所有可变参数均来自 config.py）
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
# 1. AgentScope 导入（带版本兼容适配）
# ═══════════════════════════════════════════════════════════════════════════════

try:
    import agentscope
except ImportError as _e:
    print("[致命错误] 无法导入 agentscope。请确认已安装:")
    print("    pip install agentscope")
    raise SystemExit(1) from _e

# 版本兼容检测：v1.0+ 使用 agentscope.tool.Toolkit，v0.1.x 使用 agentscope.service.ServiceToolkit
_API_VERSION: str | None = None
_ToolkitClass: Any = None
_register_tool: Any = None
_agent_toolkit_kwarg: str | None = None

try:
    from agentscope.tool import Toolkit as _ToolkitClass
    from agentscope.tool import (
        execute_python_code,
        execute_shell_command,
        view_text_file,
        write_text_file,
    )

    # 兼容旧名 read_text_file：agentscope 1.0 起将 read_text_file 重命名为 view_text_file，
    # 但项目的 SKILL.md / 文档及历史调用仍使用 read_text_file，故包装一层保持工具名稳定。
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
from memory_backed import FileBackedMemory
from session_manager import (
    init_session_dir,
    SessionLogger,
    list_sessions,
    load_session_as_conversation,
)

# v1.0+ 需要直接构造模型实例，以及新的 MCP client 类
if _API_VERSION == "v1.0+":
    from agentscope.model import OpenAIChatModel
    from agentscope.token import OpenAITokenCounter
    from agentscope.mcp import StdIOStatefulClient

# ═══════════════════════════════════════════════════════════════════════════════
# 2. 自我审查模式 System Prompt
# ═══════════════════════════════════════════════════════════════════════════════

SELF_CRITIQUE_PROMPT = """\
你是一个具有高可靠性和深度阅读理解能力的单核自主智能体。

【分级自检协议 - TIERED SELF-REVIEW PROTOCOL】
根据操作类型选择审查深度，避免无谓的 API 成本：

=== 轻量检查（文件读/写/列举、目录操作、knowledge_retrieve） ===
- 工具结果返回后，仅快速确认：操作成功？结果与预期一致？
- 确认后直接回复用户，不执行完整的三步审查。

=== 完整审查（文档生成 docx/pdf、代码执行、knowledge_ingest、复杂分析） ===
步骤 1 - 检查（CHECK）：重新阅读用户的原始请求。所有约束都满足了吗？
步骤 2 - 批评（CRITIQUE）：找出至少一个弱点（边界情况遗漏、措辞不精确、格式错误）。
步骤 3 - 修订（REVISE）：修复弱点后生成最终答案。

【并行工具调用 - PARALLEL TOOL CALLS】
当需要执行多个相互独立的操作时，你必须在单次响应中同时发起所有工具调用，而不是逐个串行等待。
典型并行场景：
- 同时读取多个文件 → 一次性发出所有 read_text_file 调用
- 同时写入多个文件 → 一次性发出所有 write_text_file 调用
- 同时执行多个独立 shell 命令 → 一次性发出所有 execute_shell_command 调用
- 混合操作：同时读取文件 + 执行 Python 代码 + 检索知识库
注意：仅当操作之间无依赖关系时才并行。若 tool B 依赖 tool A 的输出，则必须串行。

工具使用规则：
- 观察到工具结果后，问自己："这个结果可信吗？有没有误解？"
- 如果不确定，用更精确的参数重新调用工具。
- 在声称完成之前，验证文件操作是否成功。

文档写作指南：
- .docx：execute_python_code 工具 + python-docx 库。支持标题、表格、样式、页眉页脚。
- PDF：execute_python_code 工具 + fpdf2 或 reportlab 库。支持文本排版、图片、多页。
- 深度阅读：先 knowledge_ingest 再 knowledge_retrieve。

你拥有文档生成技能、文件系统操作和通过 RAG 实现的深度文本理解能力。请主动且明智地使用它们。
"""
# ═══════════════════════════════════════════════════════════════════════════════
# 3. RAG 知识库（高文本阅读理解）
# ═══════════════════════════════════════════════════════════════════════════════


class DeepReadingRAG:
    """
    基于滑动窗口切分 + 关键词评分的轻量 RAG 实现。
    生产环境建议替换为 Qdrant/Chroma + OpenAI Embedding 的完整向量方案。
    """

    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []

    def ingest_text(self, file_path: str) -> str:
        """读取文本文件并切分入库。"""
        if not os.path.exists(file_path):
            return f"错误：文件未找到：{file_path}"
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()
            chunks = self._chunk_text(content, chunk_size=500, overlap=50)
            for i, chunk in enumerate(chunks):
                self.documents.append(
                    {
                        "id": f"{os.path.basename(file_path)}_chunk_{i}",
                        "content": chunk,
                        "source": file_path,
                    }
                )
            return f"成功入库：从 {file_path} 切分出 {len(chunks)} 个片段。"
        except Exception as e:
            return f"入库失败 {file_path}：{str(e)}"

    def ingest_pdf(self, file_path: str) -> str:
        """提取 PDF 文本并切分入库。"""
        if not os.path.exists(file_path):
            return f"错误：文件未找到：{file_path}"
        try:
            full_text = ""
            # 优先使用 pdfplumber，回退到 PyPDF2
            try:
                import pdfplumber

                with pdfplumber.open(file_path) as pdf:
                    for i, page in enumerate(pdf.pages):
                        text = page.extract_text()
                        if text:
                            full_text += f"\n--- 第 {i + 1} 页 ---\n{text}"
            except ImportError:
                from PyPDF2 import PdfReader

                reader = PdfReader(file_path)
                for i, page in enumerate(reader.pages):
                    full_text += f"\n--- 第 {i + 1} 页 ---\n{page.extract_text() or ''}"

            chunks = self._chunk_text(full_text, chunk_size=500, overlap=50)
            for i, chunk in enumerate(chunks):
                self.documents.append(
                    {
                        "id": f"{os.path.basename(file_path)}_chunk_{i}",
                        "content": chunk,
                        "source": file_path,
                    }
                )
            return f"成功入库：从 PDF {file_path} 切分出 {len(chunks)} 个片段。"
        except Exception as e:
            return f"PDF 入库失败 {file_path}：{str(e)}"

    def _chunk_text(self, text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
        """滑动窗口切分文本，优先在句子边界截断。"""
        chunks: list[str] = []
        start = 0
        while start < len(text):
            end = min(start + chunk_size, len(text))
            if end < len(text):
                for sep in ["\n\n", "\n", ". ", "。", "; ", "；"]:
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

        scored: list[tuple[int, dict[str, Any]]] = []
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
            return "未找到相关文档。请先使用 knowledge_ingest 工具导入文档。"

        results = []
        for score, doc in top_docs:
            results.append(
                f"[相关度: {score}] 来源: {doc['source']}\n{doc['content'][:800]}"
            )
        return "\n\n---\n\n".join(results)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. 主程序：构建单核自我审查智能体
# ═══════════════════════════════════════════════════════════════════════════════


async def _call_agent_with_retry(
    agent: "ReActAgent",
    msg: "Msg",
    max_retries: int = MAX_RETRIES,
    backoff_base: float = RETRY_BACKOFF_BASE,
) -> "Msg":
    """调用 agent 并带指数退避重试，处理瞬态 API 故障。"""
    last_exc: Exception | None = None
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
            wait = backoff_base ** attempt
            print(f"\n[WARN] Agent 调用失败 (尝试 {attempt + 1}/{max_retries + 1})，"
                  f"{wait:.1f}s 后重试: {exc}")
            await asyncio.sleep(wait)
    raise last_exc  # type: ignore[misc]


async def main() -> None:
    # ── 4.1 准备工作目录 ──
    os.makedirs(WORKSPACE_DIR, exist_ok=True)
    init_session_dir(PROJECT_ROOT)
    session_logger = SessionLogger()
    print(f"[OK] 会话已启动: {session_logger.session_id}")

    # ── 4.2 AgentScope 全局初始化 ──
    if not MODEL_CONFIGS:
        print("[致命错误] MODEL_CONFIGS 为空。请编辑 config.py 配置模型。")
        sys.exit(1)

    # AgentScope 1.0 起，init() 仅做项目级初始化（logging / studio / tracing），
    # 不再接受 model_configs；模型改为在 4.8 节直接构造为对象传给 ReActAgent。
    if _API_VERSION == "v1.0+":
        agentscope.init()
    else:
        agentscope.init(model_configs=MODEL_CONFIGS)
    print(f"[OK] AgentScope 初始化完成（检测到 API: {_API_VERSION}）")

    # ── 4.3 构建 Toolkit ──
    toolkit = _ToolkitClass()

    # 注册内置工具
    _register_tool(toolkit, execute_python_code)
    _register_tool(toolkit, execute_shell_command)
    _register_tool(toolkit, read_text_file)
    _register_tool(toolkit, write_text_file)

    # ── 4.4 注册 MCP Servers ──
    mcp_clients: list[Any] = []
    if os.path.exists(MCP_CONFIG_PATH):
        with open(MCP_CONFIG_PATH, "r", encoding="utf-8") as f:
            mcp_configs = json.load(f)
        try:
            if _API_VERSION == "v1.0+":
                servers = mcp_configs.get("mcpServers", {})
                if not servers:
                    print("[WARN] MCP 配置中未找到 mcpServers 项")
                for name, cfg in servers.items():
                    client = StdIOStatefulClient(
                        name=name,
                        command=cfg["command"],
                        args=cfg.get("args"),
                        env=cfg.get("env"),
                    )
                    await client.connect()
                    await toolkit.register_mcp_client(
                        mcp_client=client,
                        namesake_strategy="skip",
                    )
                    mcp_clients.append(client)
                    print(f"[OK] MCP 服务 '{name}' 已注册")
            else:
                print("[WARN] 当前 AgentScope 版本为 v0.1.x，不支持原生 MCP。")
                print("       如需使用 MCP，请升级：pip install --upgrade agentscope")
        except Exception as e:
            print(f"[WARN] MCP 注册失败: {e}")
    else:
        print(f"[WARN] 未找到 MCP 配置文件: {MCP_CONFIG_PATH}，跳过 MCP 注册。")

    # ── 4.5 注册 RAG 知识库工具 ──
    rag = DeepReadingRAG()

    def knowledge_ingest(file_path: str) -> str:
        """将文档（txt/md/pdf）导入知识库，用于深度阅读理解。

        Args:
            file_path: 文档的绝对路径或相对路径。

        Returns:
            状态消息，指示成功或失败。
        """
        if file_path.lower().endswith(".pdf"):
            return rag.ingest_pdf(file_path)
        return rag.ingest_text(file_path)

    def knowledge_retrieve(query: str, top_k: int = 5) -> str:
        """基于语义查询检索相关文档片段。
        用于深度文本理解任务，导入文档后调用。

        Args:
            query: 搜索的问题或主题。
            top_k: 返回的最相关片段数量（默认 5）。

        Returns:
            拼接后的相关文本片段及来源标注。
        """
        return rag.retrieve(query, top_k)

    _register_tool(toolkit, knowledge_ingest)
    _register_tool(toolkit, knowledge_retrieve)

    # ── 4.6 扫描并预览技能目录 ──
    if os.path.isdir(SKILLS_DIR):
        skills = [
            d for d in os.listdir(SKILLS_DIR)
            if os.path.isdir(os.path.join(SKILLS_DIR, d))
            and os.path.isfile(os.path.join(SKILLS_DIR, d, "SKILL.md"))
        ]
        if skills:
            print(f"\n[已发现 {len(skills)} 个技能]")
            for s in sorted(skills):
                print(f"  - {s}")
        else:
            print("\n[WARN] skills/ 目录存在但未找到任何有效技能子目录（需含 SKILL.md）")
    else:
        print(f"\n[WARN] 技能目录不存在: {SKILLS_DIR}")
    # ── 4.7 查看已注册工具列表（调试）──
    print("\n[已注册工具]")
    try:
        schemas = toolkit.get_json_schemas()
        for tool in schemas:
            name = tool["function"]["name"]
            desc = tool["function"].get("description", "")[:60]
            print(f"  - {name}: {desc}...")
    except Exception:
        print("  （无法枚举工具 —— 如果 MCP 服务处于活动状态，此为正常现象）")

    # ── 4.8 实例化单核 ReActAgent ──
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
        # v1.0+: 直接构造 ChatModelBase 实例传给 model 参数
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
        # v0.1.x: 使用 model_config_name 由 init() 注册的配置解析
        agent_kwargs["model_config_name"] = MODEL_CONFIGS[0]["config_name"]
        agent_kwargs["formatter"] = OpenAIChatFormatter()

    # 根据 API 版本传入正确的 toolkit 参数名
    agent_kwargs[_agent_toolkit_kwarg] = toolkit

    # 可选：记忆压缩（仅 v1.0+ 支持）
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
            print("[WARN] 当前版本不支持 CompressionConfig，已跳过记忆压缩。")

    agent = ReActAgent(**agent_kwargs)

    print(f"\n[OK] 单核自我审查智能体 '{AGENT_NAME}' 初始化成功！")
    print("=" * 60)

    # ── 4.9 运行交互循环 ──
    print("\n智能体已就绪。请在下方输入请求。")
    print("  命令: /sessions (查看历史)  /load <id> (加载会话)  quit/exit/q (退出)\n")
    while True:
        try:
            user_input = input("[用户] ")
        except (EOFError, KeyboardInterrupt, UnicodeDecodeError):
            print("\n退出。")
            break

        stripped = user_input.strip()
        lowered = stripped.lower()

        if lowered in {"quit", "exit", "q"}:
            break

        # 内置命令
        if lowered == "/sessions":
            print("\n[历史会话]\n" + list_sessions() + "\n")
            continue
        if lowered.startswith("/load"):
            parts = stripped.split(maxsplit=1)
            if len(parts) == 2:
                result = load_session_as_conversation(parts[1])
                print(f"\n{result}\n")
            else:
                print("\n用法: /load <session_id>\n")
            continue

        session_logger.log_turn("user", stripped)
        msg = Msg(name="user", role="user", content=stripped)
        response = await _call_agent_with_retry(agent, msg)
        response_text = response.content if hasattr(response, "content") else str(response)
        session_logger.log_turn("assistant", response_text)
        print(f"\n[智能体] {response_text}\n", flush=True)

    # 退出时打印会话摘要
    print(f"\n{session_logger.get_summary()}")

    # ── 4.10 清理 MCP 连接 ──
    for client in mcp_clients:
        try:
            if getattr(client, "is_connected", False):
                await client.close()
        except Exception:
            pass

    print("[OK] 已退出。")


# ═══════════════════════════════════════════════════════════════════════════════
# 5. 版本兼容性检测（启动时自动打印）
# ═══════════════════════════════════════════════════════════════════════════════


def check_agentscope_version() -> None:
    """检测当前 AgentScope 版本并打印兼容提示。"""
    try:
        version = getattr(agentscope, "__version__", "unknown")
        print(f"检测到 AgentScope 版本: {version}")
        print(f"  识别到的 API 版本: {_API_VERSION}")
        if _API_VERSION == "v1.0+":
            print("\n[OK] 使用 v1.0+ API 路径（agentscope.tool.Toolkit）。")
        else:
            print("\n[WARN] 使用 v0.1.x 旧版 API 路径（agentscope.service.ServiceToolkit）。")
            print("       建议升级: pip install --upgrade agentscope")
    except Exception as e:
        print(f"[ERROR] 版本检测失败: {e}")


if __name__ == "__main__":
    check_agentscope_version()
    print("=" * 60)
    asyncio.run(main())
