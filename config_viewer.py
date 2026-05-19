"""
config_viewer.py —— 配置可视化接口

运行本脚本可查看当前 config.py 中的全部配置，
支持终端表格展示、配置合法性预检、以及 MCP 配置概览。

用法:
    python config_viewer.py
"""

import json
import os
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
)


def _box_line(text: str, width: int = 78) -> str:
    """在指定宽度内居中并加边框。"""
    padding = max(0, width - len(text) - 2)
    left = padding // 2
    right = padding - left
    return "║" + " " * left + text + " " * right + "║"


def _print_box_header(title: str) -> None:
    print("╔" + "═" * 78 + "╗")
    print(_box_line(title))
    print("╠" + "═" * 78 + "╣")


def _print_box_footer() -> None:
    print("╚" + "═" * 78 + "╝")


def _print_box_row(key: str, value: str, highlight: bool = False) -> None:
    """打印键值行，超出宽度自动截断。"""
    key_part = f"  {key}: "
    max_val_width = 78 - len(key_part) - 2
    if len(value) > max_val_width:
        value = value[: max_val_width - 3] + "..."
    line = key_part + value
    if highlight:
        line = f"  >>> {key}: {value} <<<"
    print("║" + line.ljust(78) + "║")


def print_api_config() -> None:
    """展示模型与 API 配置。"""
    _print_box_header("【模型与 API 配置】")
    for idx, cfg in enumerate(MODEL_CONFIGS, 1):
        _print_box_row(f"模型 #{idx} 配置名", cfg.get("config_name", "N/A"), highlight=True)
        _print_box_row("  model_type", cfg.get("model_type", "N/A"))
        _print_box_row("  model_name", cfg.get("model_name", "N/A"))
        _print_box_row("  api_key", "✓ 已填写" if cfg.get("api_key") else "✗ 未填写（将尝试环境变量）")
        _print_box_row("  base_url", cfg.get("base_url") or "（使用官方默认地址）")
        _print_box_row("  temperature", str(cfg.get("temperature", "N/A")))
        _print_box_row("  max_tokens", str(cfg.get("max_tokens", "N/A")))
        if idx < len(MODEL_CONFIGS):
            print("╠" + "─" * 78 + "╣")
    _print_box_footer()
    print()


def print_agent_config() -> None:
    """展示 Agent 行为配置。"""
    _print_box_header("【Agent 行为配置】")
    _print_box_row("Agent 名称", AGENT_NAME)
    _print_box_row("最大迭代次数", str(MAX_ITERS))
    _print_box_row("流式输出", "启用" if STREAM_ENABLED else "关闭")
    _print_box_row("记忆压缩", "启用" if COMPRESSION_ENABLE else "关闭")
    if COMPRESSION_ENABLE:
        _print_box_row("压缩触发阈值", f"{COMPRESSION_TRIGGER_THRESHOLD} tokens")
        _print_box_row("保留最近消息数", str(COMPRESSION_KEEP_RECENT))
    _print_box_footer()
    print()


def print_path_config() -> None:
    """展示路径配置。"""
    _print_box_header("【路径配置】")
    _print_box_row("项目根目录", PROJECT_ROOT)
    _print_box_row("工作目录", WORKSPACE_DIR)
    _print_box_row("  目录存在?", "是" if os.path.isdir(WORKSPACE_DIR) else "否（运行时将自动创建）")
    _print_box_row("MCP 配置文件", MCP_CONFIG_PATH)
    _print_box_row("  文件存在?", "是" if os.path.isfile(MCP_CONFIG_PATH) else "否")
    _print_box_row("技能目录", SKILLS_DIR)
    _print_box_row("  目录存在?", "是" if os.path.isdir(SKILLS_DIR) else "否")
    _print_box_footer()
    print()


def print_mcp_preview() -> None:
    """展示 MCP 配置概览。"""
    _print_box_header("【MCP 配置概览】")
    if not os.path.isfile(MCP_CONFIG_PATH):
        _print_box_row("状态", "mcp_config.json 不存在，MCP 服务将不会加载")
        _print_box_footer()
        print()
        return

    try:
        with open(MCP_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        _print_box_row("状态", f"读取失败: {e}")
        _print_box_footer()
        print()
        return

    servers = data.get("mcpServers", {})
    if not servers:
        _print_box_row("状态", "mcpServers 为空")
    else:
        _print_box_row("已配置服务数", str(len(servers)))
        for name, info in servers.items():
            cmd = info.get("command", "N/A")
            args = " ".join(info.get("args", []))
            _print_box_row(f"  • {name}", f"{cmd} {args}")
    _print_box_footer()
    print()


def print_skill_preview() -> None:
    """展示技能目录概览。"""
    _print_box_header("【技能目录概览】")
    if not os.path.isdir(SKILLS_DIR):
        _print_box_row("状态", "skills 目录不存在")
        _print_box_footer()
        print()
        return

    found = []
    for entry in os.listdir(SKILLS_DIR):
        skill_path = os.path.join(SKILLS_DIR, entry)
        md_path = os.path.join(skill_path, "SKILL.md")
        if os.path.isdir(skill_path):
            found.append((entry, os.path.isfile(md_path)))

    if not found:
        _print_box_row("状态", "skills 目录下未发现任何技能子目录")
    else:
        _print_box_row("已发现技能数", str(len(found)))
        for name, ok in found:
            status = "✓ SKILL.md 就绪" if ok else "✗ 缺少 SKILL.md"
            _print_box_row(f"  • {name}", status)
    _print_box_footer()
    print()


def run_health_check() -> list[str]:
    """执行配置健康检查，返回问题列表。"""
    issues: list[str] = []

    # 检查模型配置
    if not MODEL_CONFIGS:
        issues.append("MODEL_CONFIGS 为空，至少需配置一个模型")
    for cfg in MODEL_CONFIGS:
        if not cfg.get("config_name"):
            issues.append("存在 config_name 为空的模型配置")
        if not cfg.get("model_name"):
            issues.append(f"模型 '{cfg.get('config_name', '?')}' 未指定 model_name")
        if not cfg.get("api_key") and not os.getenv("OPENAI_API_KEY"):
            issues.append(
                f"模型 '{cfg.get('config_name', '?')}' 未填写 api_key，"
                "且环境变量 OPENAI_API_KEY 也未设置"
            )

    # 检查工作目录
    if not os.path.isdir(WORKSPACE_DIR):
        issues.append(f"工作目录不存在: {WORKSPACE_DIR}（agent.py 启动时会自动创建）")

    # 检查 MCP 配置
    if not os.path.isfile(MCP_CONFIG_PATH):
        issues.append("mcp_config.json 不存在，MCP 服务（如 filesystem）将不会加载")

    # 检查技能目录
    if not os.path.isdir(SKILLS_DIR):
        issues.append("skills 目录不存在")
    else:
        for entry in os.listdir(SKILLS_DIR):
            md = os.path.join(SKILLS_DIR, entry, "SKILL.md")
            if os.path.isdir(os.path.join(SKILLS_DIR, entry)) and not os.path.isfile(md):
                issues.append(f"技能 '{entry}' 缺少 SKILL.md")

    return issues


def print_health_check() -> None:
    """打印健康检查结果。"""
    _print_box_header("【配置健康检查】")
    issues = run_health_check()
    if not issues:
        _print_box_row("结果", "✓ 未发现明显配置问题")
    else:
        _print_box_row("结果", f"发现 {len(issues)} 项警告/问题:")
        for i, issue in enumerate(issues, 1):
            _print_box_row(f"  {i}", issue)
    _print_box_footer()
    print()


def main() -> None:
    print()
    print_api_config()
    print_agent_config()
    print_path_config()
    print_mcp_preview()
    print_skill_preview()
    print_health_check()

    print("提示: 如需修改配置，请编辑 config.py 中的 MODEL_CONFIGS 字典。")
    print("      修改完成后再次运行本脚本即可预览更新后的配置。")


if __name__ == "__main__":
    main()
