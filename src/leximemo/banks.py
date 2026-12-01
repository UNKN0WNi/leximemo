"""内置词库：从 banks/manifest.json 读取定义，按需导入到 SQLite。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

from .storage import Store

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = PROJECT_ROOT / "banks" / "manifest.json"


def load_manifest() -> Dict[str, dict]:
    """返回 {bank_id: {name, file, description}}；文件缺失时返回空字典。"""
    if not MANIFEST_PATH.exists():
        return {}
    with MANIFEST_PATH.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else {}


def sync_builtin_banks(store: Store) -> Dict[str, int]:
    """注册内置词库，并把尚未导入的词库写入数据库。

    已存在单词的词库不会被重复导入；同一单词可同时属于多个词库。
    返回 {bank_id: 本次新增单词数}。
    """
    manifest = load_manifest()
    added: Dict[str, int] = {}
    for bank_id, meta in manifest.items():
        name = meta.get("name", bank_id)
        description = meta.get("description", "")
        store.register_bank(bank_id, name, description, builtin=True)
        csv_path = PROJECT_ROOT / meta.get("file", "")
        if not csv_path.exists():
            continue
        # 词库已导入过则跳过，避免重复导入
        if store.words_in_bank(bank_id) > 0:
            continue
        added[bank_id] = store.import_csv(str(csv_path), bank=bank_id)
    return added


def bank_options(store: Store) -> List[Dict]:
    """给前端下拉框用的选项，第一项是「全部词库」。"""
    options = [{"id": "", "name": "全部词库", "count": store.stats()["active"]}]
    for bank in store.list_banks():
        options.append({
            "id": bank["id"],
            "name": bank["name"],
            "count": bank["count"],
            "description": bank["description"] or "",
        })
    return options
