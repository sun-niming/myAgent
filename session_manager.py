"""
会话管理器 —— 支持会话存档、查询和加载

每个会话是一个 JSONL 文件，存放在 sessions/ 目录下。
文件名格式: session_<id>.jsonl
"""
import datetime
import json
import os
import uuid
from typing import Optional


SESSION_DIR: str = ""


def init_session_dir(base_dir: str) -> None:
    """初始化会话存储目录。"""
    global SESSION_DIR
    SESSION_DIR = os.path.join(base_dir, "sessions")
    os.makedirs(SESSION_DIR, exist_ok=True)


class SessionLogger:
    """单次会话的写入器，按行追加 JSONL。"""

    def __init__(self) -> None:
        self.session_id: str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + f"_{uuid.uuid4().hex[:6]}"
        self.file_path: str = os.path.join(SESSION_DIR, f"session_{self.session_id}.jsonl")
        self.turn_count: int = 0

    def log_turn(self, role: str, content: str) -> None:
        """记录一轮对话。"""
        self.turn_count += 1
        record = {
            "session_id": self.session_id,
            "turn": self.turn_count,
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "role": role,   # "user" or "assistant"
            "content": content,
        }
        with open(self.file_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def get_summary(self) -> str:
        """返回当前会话摘要。"""
        return f"会话 {self.session_id} — 共 {self.turn_count} 轮对话"


def list_sessions() -> str:
    """列出所有历史会话。"""
    if not SESSION_DIR or not os.path.isdir(SESSION_DIR):
        return "会话目录不存在。"
    files = sorted(
        [f for f in os.listdir(SESSION_DIR) if f.endswith(".jsonl")],
        reverse=True,
    )
    if not files:
        return "暂无历史会话。"
    lines = []
    for f in files:
        file_path = os.path.join(SESSION_DIR, f)
        sid = f.replace("session_", "").replace(".jsonl", "")
        size = os.path.getsize(file_path)
        # Count turns
        turns = 0
        first_ts = ""
        last_ts = ""
        try:
            with open(file_path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    turns += 1
                    rec = json.loads(line)
                    if not first_ts:
                        first_ts = rec.get("timestamp", "")
                    last_ts = rec.get("timestamp", "")
        except Exception:
            pass
        first_ts_short = first_ts[:16] if first_ts else "?"
        last_ts_short = last_ts[11:16] if last_ts else "?"
        lines.append(
            f"  [{sid}] {first_ts_short} ~ {last_ts_short}  "
            f"{turns // 2} 轮对话, {size} bytes"
        )
    return "\n".join(lines)


def load_session(session_id: str) -> Optional[list[dict]]:
    """加载指定会话的全部记录。返回记录列表或 None。"""
    if not SESSION_DIR:
        return None
    file_path = os.path.join(SESSION_DIR, f"session_{session_id}.jsonl")
    if not os.path.exists(file_path):
        return None
    records = []
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def load_session_as_conversation(session_id: str) -> Optional[str]:
    """加载会话并格式化为可读文本。"""
    records = load_session(session_id)
    if records is None:
        return f"会话 {session_id} 不存在。"
    if not records:
        return f"会话 {session_id} 为空。"
    lines = [f"=== 会话 {session_id} ==="]
    for r in records:
        role_tag = "[用户]" if r["role"] == "user" else "[智能体]"
        ts = r.get("timestamp", "")[:19]
        lines.append(f"[{ts}] {role_tag} {r['content'][:500]}")
    return "\n".join(lines)
