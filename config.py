"""
config.py —— 全项目可变配置集中管理

所有 API 凭证、模型参数、路径、开关均在此文件维护。
agent.py 运行时会从此文件导入配置，请勿在 agent.py 中硬编码。
"""

import os

# 自动加载项目根目录下的 .env 文件（如果存在）
# 优先级：已存在的环境变量 > .env 文件
_DOTENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.isfile(_DOTENV_PATH):
    try:
        with open(_DOTENV_PATH, "r", encoding="utf-8") as _f:
            for _line in _f:
                _line = _line.strip()
                if _line and not _line.startswith("#") and "=" in _line:
                    _key, _, _val = _line.partition("=")
                    _key = _key.strip()
                    _val = _val.strip().strip('"').strip("'")
                    # 只在环境变量未设置时从 .env 读取
                    if _key not in os.environ:
                        os.environ[_key] = _val
    except Exception:
        pass  # .env 解析失败静默忽略

# ╔══════════════════════════════════════════════════════════════════════════════╗
# ║                                                                              ║
# ║                         【模型与 API 配置区域】                               ║
# ║                                                                              ║
# ║     ⚠️  这是全项目唯一需要填写 API 凭证和模型参数的地方！                      ║
# ║     ⚠️  修改下方字典后，运行 config_viewer.py 可预览当前配置。                  ║
# ║                                                                              ║
# ╚══════════════════════════════════════════════════════════════════════════════╝

MODEL_CONFIGS = [
    {
        # 配置标识名，必须与 ReActAgent 的 model_config_name 参数一致
        "config_name": "llm",

        # 模型提供商类型
        # 可选值: "openai_chat", "dashscope_chat", "anthropic", "zhipu", "ollama_chat" 等
        "model_type": "dp",

        # 具体模型名
        "model_name": "deepseek-v4-pro",

        # API 密钥（必须通过环境变量 OPENAI_API_KEY 设置，严禁硬编码）
        "api_key": os.getenv("OPENAI_API_KEY", ""),

        # 自定义 API 基地址（留空时使用官方默认地址）
        # 常见代理示例:
        #   - OpenRouter: "https://openrouter.ai/api/v1"
        #   - 中转代理: "https://api.xxx.com/v1"
        #   - 本地 Ollama: "http://localhost:11434/v1"
        "base_url": os.getenv("OPENAI_BASE_URL", "https://api.deepseek.com"),

        # 温度参数（0~2，越低越确定，越高越 creative）
        "temperature": 0.7,

        # 单次请求最大 token 数
        "max_tokens": 4096,
    },
    # ── 如需多模型备份，可取消注释并配置第二个模型 ──
    # {
    #     "config_name": "llm-backup",
    #     "model_type": "openai_chat",
    #     "model_name": "gpt-4o-mini",
    #     "api_key": os.getenv("OPENAI_API_KEY", ""),
    #     "base_url": os.getenv("OPENAI_BASE_URL", ""),
    #     "temperature": 0.7,
    #     "max_tokens": 4096,
    # },
]

# ╔══════════════════════════════════════════════════════════════════════════════╗
# ║                                                                              ║
# ║                         【模型与 API 配置区域 结束】                          ║
# ║                                                                              ║
# ╚══════════════════════════════════════════════════════════════════════════════╝


# ───────────────────────────────────────────────
# 其他全局配置
# ───────────────────────────────────────────────

# 项目根目录（自动推导，通常无需修改）
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))

# 工作目录（Agent 可读写文件的唯一区域；MCP filesystem 白名单应指向此处）
WORKSPACE_DIR = os.path.join(PROJECT_ROOT, "workspace")

# MCP 配置文件路径
MCP_CONFIG_PATH = os.path.join(PROJECT_ROOT, "mcp_config.json")

# 技能目录路径
SKILLS_DIR = os.path.join(PROJECT_ROOT, "skills")

# Agent 名称
AGENT_NAME = "CoreAssistant"

# ReActAgent 最大迭代次数（含工具调用），防止无限循环
MAX_ITERS = 20

# 记忆压缩开关（长文档处理时建议开启）
COMPRESSION_ENABLE = True
COMPRESSION_TRIGGER_THRESHOLD = 120000  # token 阈值
COMPRESSION_KEEP_RECENT = 4            # 保留最近 N 条消息不压缩

# 流式输出开关（开启后智能体逐 token 输出，感知速度更快）
# 要求 AgentScope >= v1.0 且模型 API 支持 SSE streaming
STREAM_ENABLED = True

# API 调用重试配置（防止网络抖动/限流导致会话中断）
MAX_RETRIES = 3            # 最大重试次数
RETRY_BACKOFF_BASE = 2.0   # 指数退避基数（秒），实际等待 = base ** attempt
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}  # 可重试的 HTTP 状态码

# 持久化记忆文件路径（JSONL 格式；设为 None 则使用纯内存模式）
MEMORY_FILE = os.path.join(PROJECT_ROOT, "memory.jsonl")
