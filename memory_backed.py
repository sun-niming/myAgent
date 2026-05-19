"""
持久化文件记忆后端 —— 基于 JSONL 的消息存储

每行一个 Msg.to_dict() 序列化对象，支持跨 session 记忆。
"""
import json
import os
from typing import Optional

from agentscope.memory import InMemoryMemory
from agentscope.message import Msg


class FileBackedMemory(InMemoryMemory):
    """封装 InMemoryMemory，追加写入 JSONL 文件实现持久化。"""

    def __init__(self, file_path: str) -> None:
        super().__init__()
        self.file_path: str = file_path
        self._loaded_ids: set[str] = set()
        if os.path.exists(file_path):
            self._load_from_file()

    def _load_from_file(self) -> None:
        """从 JSONL 文件恢复历史消息到内存。"""
        count = 0
        with open(self.file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = Msg.from_dict(json.loads(line))
                    msg_id = getattr(msg, "id", None)
                    if msg_id and msg_id in self._loaded_ids:
                        continue
                    if msg_id:
                        self._loaded_ids.add(msg_id)
                    super().add(msg)
                    count += 1
                except (json.JSONDecodeError, KeyError, TypeError):
                    pass
        if count:
            print(f"[OK] 从 {self.file_path} 加载了 {count} 条历史消息")

    def add(self, memories, marks=None, allow_duplicates=False, **kwargs) -> None:
        """添加消息并追加到文件。"""
        super().add(memories, marks=marks, allow_duplicates=allow_duplicates, **kwargs)
        # 确保写入单条或列表
        msgs = memories if isinstance(memories, list) else [memories]
        os.makedirs(os.path.dirname(self.file_path), exist_ok=True)
        with open(self.file_path, "a", encoding="utf-8") as f:
            for msg in msgs:
                if not isinstance(msg, Msg):
                    continue
                msg_id = getattr(msg, "id", None)
                if msg_id and msg_id in self._loaded_ids:
                    continue
                if msg_id:
                    self._loaded_ids.add(msg_id)
                f.write(json.dumps(msg.to_dict(), ensure_ascii=False) + "\n")

    def clear(self) -> None:
        """清空内存和文件。"""
        super().clear()
        self._loaded_ids.clear()
        if os.path.exists(self.file_path):
            os.remove(self.file_path)
