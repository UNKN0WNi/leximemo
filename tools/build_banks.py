"""从开源词库 kajweb/dict 生成项目内置词库 CSV。

数据来源：https://github.com/kajweb/dict （词库由有道/新东方整理，仓库按其说明使用）。
原始词库为 JSON Lines，逐行形如：
  {"headWord": "abruptly", "content": {"word": {"content": {
      "usphone": "ə'brʌptli", "trans": [{"tranCn": "突然地", "pos": "adv"}], ...
  }}}}}

运行：
  python tools/build_banks.py
输出：
  banks/cet4.csv  cet6.csv  kaoyan.csv  ielts.csv  toefl.csv  gre.csv
"""
from __future__ import annotations

import csv
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "_third_party"
OUT = ROOT / "banks"

# 词库 zip -> 输出 csv -> 标签前缀
JOBS = [
    ("1521164649209_CET4_1.zip", "cet4.csv", "CET4"),
    ("1521164668667_CET6_1.zip", "cet6.csv", "CET6"),
    ("1521164669833_KaoYan_1.zip", "kaoyan.csv", "考研"),
    ("1521164657744_IELTS_2.zip", "ielts.csv", "IELTS"),
    ("1521164667985_TOEFL_3.zip", "toefl.csv", "TOEFL"),
    ("1521164677706_GRE_3.zip", "gre.csv", "GRE"),
]

MAX_MEANING = 240


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\n", " ")).strip()


def parse_meaning(entry: dict) -> str:
    parts = []
    for t in entry.get("trans") or []:
        tran = clean(t.get("tranCn", ""))
        pos = clean(t.get("pos", ""))
        if not tran:
            continue
        item = f"{pos}. {tran}" if pos and len(tran) < 40 else tran
        if item not in parts:
            parts.append(item)
        if sum(len(p) for p in parts) > MAX_MEANING:
            break
    return "；".join(parts)[:MAX_MEANING]


def convert(zip_name: str, csv_name: str, tag: str) -> int:
    zpath = SRC / zip_name
    if not zpath.exists():
        print(f"跳过 {zip_name}：找不到原始词库")
        return 0
    rows = []
    with zipfile.ZipFile(zpath) as zf:
        for name in zf.namelist():
            if not name.endswith(".json"):
                continue
            raw = zf.read(name).decode("utf-8-sig", errors="replace")
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                term = clean(obj.get("headWord", ""))
                if not term or not re.fullmatch(r"[A-Za-z][A-Za-z'\- ]*", term):
                    continue
                content = (
                    obj.get("content", {}).get("word", {}).get("content", {}) or {}
                )
                meaning = parse_meaning(content)
                if not meaning:
                    continue
                phone = clean(content.get("usphone") or content.get("ukphone") or "")
                if phone:
                    phone = f"/{phone.strip('/')}/"
                pos_values = []
                for t in content.get("trans") or []:
                    p = clean(t.get("pos", ""))
                    if p and p not in pos_values:
                        pos_values.append(p)
                tags = "|".join([tag] + pos_values[:4])
                rows.append((term.lower(), meaning, phone, tags))

    # 按单词去重，保留首次出现
    seen = set()
    unique = []
    for row in rows:
        if row[0] in seen:
            continue
        seen.add(row[0])
        unique.append(row)

    out = OUT / csv_name
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["term", "meaning", "phonetic", "tags"])
        writer.writerows(unique)
    print(f"{csv_name}: {len(unique)} 词（来源 {zip_name}）")
    return len(unique)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total = sum(convert(*job) for job in JOBS)
    print(f"合计 {total} 词")


if __name__ == "__main__":
    main()
