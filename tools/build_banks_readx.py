"""从开源词库 read-x/English 生成项目内置词库 CSV。

数据来源：https://github.com/read-x/English （CC 授权的个人学习词库集合）。
原始词库为 xlsx，列结构统一：单词 / 英音 / 美音 / 释义。
运行前先把需要的 xlsx 放到 _third_party/readx/，然后：
  python tools/build_banks_readx.py
输出：
  banks/bec.csv     商务英语（BEC 初/中/高级 + 乱序版合并去重）
  banks/global.csv  国际英语（剑桥国际教程 + 朗文国际教程合并去重）
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

try:
    import openpyxl
except ImportError:
    raise SystemExit("需要 openpyxl：pip install openpyxl（仅构建词库时需要，运行项目不需要）")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "_third_party" / "readx"
OUT = ROOT / "banks"

MAX_MEANING = 240
TERM_RE = re.compile(r"[A-Za-z][A-Za-z'\- ]*")
# 原表中用这些占位值表示"无释义"，这类词条背了没有意义
EMPTY_MEANINGS = {"无", "", "-", "—", "null", "none", "n/a"}

JOBS = {
    "bec.csv": (
        "BEC",
        [
            "BEC初级词汇精选.xlsx",
            "BEC中级词汇精选.xlsx",
            "BEC高级词汇精选.xlsx",
            "BEC词汇乱序版.xlsx",
        ],
    ),
    "global.csv": (
        "国际英语",
        [
            "剑桥国际英语教程入门级.xlsx",
            "剑桥国际英语教程1.xlsx",
            "剑桥国际英语教程2.xlsx",
            "剑桥国际英语教程3.xlsx",
            "朗文国际英语教程(Side by Side)第1册.xlsx",
            "朗文国际英语教程(Side by Side)第2册.xlsx",
            "朗文国际英语教程(Side by Side)第3册.xlsx",
            "朗文国际英语教程(Side by Side)第4册.xlsx",
        ],
    ),
}


def clean(text) -> str:
    return re.sub(r"\s+", " ", (str(text) if text is not None else "").replace("\n", " ")).strip()


def read_xlsx(path: Path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = ws.iter_rows(values_only=True)
    header = next(rows, None) or ()
    cols = {clean(c): i for i, c in enumerate(header) if c is not None}

    def pick(row, *names):
        for n in names:
            if n in cols and cols[n] < len(row):
                return row[cols[n]]
        return None

    for row in rows:
        term = clean(pick(row, "单词", "Word"))
        if not term or not TERM_RE.fullmatch(term):
            continue
        meaning = clean(pick(row, "释义", "Definition"))
        if not meaning or meaning.lower() in EMPTY_MEANINGS:
            continue
        phone = clean(pick(row, "英音", "美音", "Phonetic")).strip("[]/ ")
        meaning = meaning[:MAX_MEANING]
        yield term.lower(), meaning, phone


def convert(csv_name: str, tag: str, files: list[str]) -> int:
    # 同一单词在多个分册出现时合并释义与音标
    merged: dict[str, dict] = {}
    for fname in files:
        path = SRC / fname
        if not path.exists():
            print(f"  跳过 {fname}：文件不存在")
            continue
        count = 0
        for term, meaning, phone in read_xlsx(path):
            count += 1
            entry = merged.setdefault(term, {"meanings": [], "phones": []})
            if meaning and meaning not in entry["meanings"]:
                entry["meanings"].append(meaning)
            if phone and phone not in entry["phones"]:
                entry["phones"].append(phone)
        print(f"  读取 {fname}: {count} 行")
    rows = []
    for term, entry in merged.items():
        meaning = "；".join(entry["meanings"])[:MAX_MEANING]
        phone = entry["phones"][0] if entry["phones"] else ""
        if phone:
            phone = f"/{phone}/"
        rows.append((term, meaning, phone, tag))
    rows.sort(key=lambda r: r[0])
    out = OUT / csv_name
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["term", "meaning", "phonetic", "tags"])
        writer.writerows(rows)
    print(f"{csv_name}: {len(rows)} 词（tag={tag}）")
    return len(rows)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    for csv_name, (tag, files) in JOBS.items():
        total += convert(csv_name, tag, files)
    print(f"合计 {total} 词")


if __name__ == "__main__":
    main()
