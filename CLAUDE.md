# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is an **AgentScope**-based single-core self-critique agent. It runs one `ReActAgent` that handles document generation (`.docx`, `.pdf`), file system operations, and lightweight RAG-based text comprehension. The agent enforces a self-review loop (Check → Critique → Revise) through its system prompt before any final output.

The main entry point is **`agent.py`** (lowercase), a complete implementation that imports all mutable settings from **`config.py`**. There is also **`config_viewer.py`**, a terminal-based config inspector. The original simplified stub (`Agent.py`, uppercase) no longer exists.

## Running the Agent

### Prerequisites
- Python >= 3.10
- Node.js >= 18 (for MCP servers via `npx`)

### Dependencies
```bash
pip install agentscope python-docx fpdf2 pdfplumber PyPDF2 qdrant-client openai mcp
```

### Startup workflow
1. Edit **`config.py`** and fill in `api_key`, `base_url`, `model_type`, and `model_name` inside `MODEL_CONFIGS`. The `model_type` field determines which AgentScope model class is used (currently `"dp"` for DeepSeek's OpenAI-compatible API; other values include `"openai_chat"`, `"dashscope_chat"`, etc.).
2. Edit **`mcp_config.json`** and ensure the `filesystem` server's `args` array has the **absolute path** to `workspace/`. The config also includes a `sequential-thinking` server for structured reasoning.
3. Preview and validate config:
   ```bash
   python config_viewer.py
   ```
4. Launch the agent:
   ```bash
   python agent.py
   ```

There are no tests, build step, or lint configuration in this repo.

## Architecture

### AgentScope Version Compatibility
`agent.py` auto-detects the installed AgentScope version at startup and adapts its API usage:
- **v1.0+**: imports `Toolkit` from `agentscope.tool`, constructs `OpenAIChatModel` directly (with `client_kwargs` for custom `base_url`), uses `register_tool_function()`, `StdIOStatefulClient` for MCP, `OpenAITokenCounter` for compression, and passes `toolkit=...` + `model=...` to `ReActAgent`.
- **v0.1.x**: falls back to `ServiceToolkit` from `agentscope.service`, uses `.add()`, and passes `model_config_name=...` + `service_toolkit=...`. No MCP support, no compression.

Note: AgentScope v1.0 renamed `read_text_file` to `view_text_file`. `agent.py` wraps `view_text_file` back as `read_text_file` to keep tool names stable for skills/docs/history. If you add code that calls the AgentScope API directly, use `view_text_file`.

If the environment has v0.1.x, MCP servers will not load (a warning is printed). Upgrade to enable MCP.

### Configuration Layer
All mutable parameters live in **`config.py`**. `agent.py` never hard-codes credentials or paths. Key config variables:
- `MODEL_CONFIGS`: list of model dicts; `config_name` must match `model_config_name` passed to `ReActAgent`.
- `WORKSPACE_DIR`: the agent's sandboxed file operation area.
- `MCP_CONFIG_PATH`: path to `mcp_config.json`.
- `SKILLS_DIR`: path to skill definitions.
- `MAX_ITERS`, `COMPRESSION_*`, `STREAM_ENABLED`: agent behavior tuning.

### Three-Layer Tool Architecture
The agent combines three tool sources into one `Toolkit`:
1. **Built-in tools**: `execute_python_code`, `execute_shell_command`, `read_text_file`, `write_text_file` — registered directly.
2. **MCP servers**: loaded dynamically from `mcp_config.json`. The default config includes `filesystem` (scoped to `workspace/`, via `@modelcontextprotocol/server-filesystem`) and `sequential-thinking` (structured reasoning, via `@modelcontextprotocol/server-sequential-thinking`). Other servers like `ragflow` (enterprise RAG) can be added.
3. **Custom RAG tools**: `knowledge_ingest` and `knowledge_retrieve`, backed by `DeepReadingRAG` (sliding-window chunking + keyword scoring).

### Skill Progressive Disclosure
Skills live in `skills/<name>/SKILL.md`. Each `SKILL.md` must have YAML front matter with `name`, `description`, and `trigger_keywords`. AgentScope loads only metadata (~100 tokens) at startup and pulls full instructions (~5000 tokens) on demand. This keeps the context window small even with many skills.

### Self-Critique System Prompt
`SELF_CRITIQUE_PROMPT` (in `agent.py`) is the mechanism that makes this a "self-critique" agent. It mandates a three-step review before final output and after every tool observation. Changes to this prompt have the largest impact on output quality and loop stability.

## Important File Mapping

| File | Purpose |
|------|---------|
| `agent.py` | Main entry point. Complete implementation with async loop, RAG, MCP loading, version adaptation. |
| `config.py` | Single source of truth for all credentials, model params, paths, and behavior switches. |
| `config_viewer.py` | Terminal config inspector and health checker. Safe to run without API keys. |
| `mcp_config.json` | MCP server definitions (`filesystem` + `sequential-thinking`). The `filesystem` path must be absolute. |
| `skills/docx/SKILL.md` | `python-docx` instructions for the agent. |
| `skills/pdf/SKILL.md` | `fpdf2` instructions for the agent. |
| `skills/file_reader/SKILL.md` | Plain-text file reading instructions for the agent. |
| `AgentScope_单核自我审查智能体配置指南.md` | Original Chinese design spec. Treat as reference, but `agent.py` is the canonical code. |
| `指南/操作指南.md` | Chinese operations guide. |
| `指南/维护指南.md` | Chinese maintenance guide. |
| `指南/升级指南.md` | Chinese upgrade guide. |

## Common Changes

- **Adding a skill**: Create `skills/<skill_name>/SKILL.md` with YAML front matter (`name`, `description`, `trigger_keywords`) followed by markdown instructions. No Python registration required — AgentScope auto-discovers.
- **Changing the LLM**: Edit `MODEL_CONFIGS` in `config.py`. Ensure `config_name` matches `model_config_name` passed to `ReActAgent`.
- **Switching to enterprise RAG**: Replace the built-in `DeepReadingRAG` with a vector DB + embedding client, or enable the `ragflow` MCP server in `mcp_config.json`.
- **Agent loops too long / hangs**: Adjust `MAX_ITERS` in `config.py`, or add an explicit iteration cap in `SELF_CRITIQUE_PROMPT`. Note: `COMPRESSION_*` settings only take effect with AgentScope v1.0+.
- **Slow token output**: Set `STREAM_ENABLED = True` in `config.py` (default) for streaming output. If the API or AgentScope version doesn't support streaming, set to `False`. You can also increase `max_tokens` to reduce round-trips.
