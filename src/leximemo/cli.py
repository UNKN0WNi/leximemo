"""命令行入口：init-db / import / enrich / due / review / stats / demo。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import timedelta
from typing import Optional

from .banks import bank_options, sync_builtin_banks
from .llm import MiniMaxClient
from .models import MemoryState, ReviewLog, Word, iso, utcnow
from .scheduler import Scheduler, SchedulerConfig, calibrate_rating
from .storage import Store, resolve_db_path


def _client(store: Store) -> MiniMaxClient:
    return MiniMaxClient(cache=store)


def cmd_init_db(args: argparse.Namespace, store: Store) -> int:
    print(f"数据库已就绪：{store.path}")
    return 0


def cmd_import(args: argparse.Namespace, store: Store) -> int:
    count = store.import_csv(args.csv, bank=args.bank)
    print(f"导入完成：新增 {count} 个单词（重复的已跳过）"
          + (f"，归入词库 {args.bank}" if args.bank else ""))
    return 0


def cmd_banks(args: argparse.Namespace, store: Store) -> int:
    added = sync_builtin_banks(store)
    if added:
        print("本次导入：" + ", ".join(f"{k}={v}" for k, v in added.items()))
    print("可用词库：")
    for bank in bank_options(store):
        print(f"  {bank['id'] or '(全部)':<10} {bank['name']:<16} {bank['count']} 词")
    return 0


def cmd_retire(args: argparse.Namespace, store: Store) -> int:
    ok = store.set_retired(args.term, not args.restore)
    if not ok:
        print(f"未找到单词：{args.term}")
        return 1
    print(f"{args.term} 已{'恢复复习' if args.restore else '永久移出复习队列'}")
    return 0


def cmd_enrich(args: argparse.Namespace, store: Store) -> int:
    word = store.get_word(args.term)
    if not word:
        print(f"未找到单词：{args.term}，请先 import")
        return 1
    data = _client(store).enrich(
        word.term, word.meaning, word.phonetic, refresh=args.refresh
    )
    store.set_note(word.term, json.dumps(data, ensure_ascii=False))
    if data.get("offline"):
        print("提示：当前为离线兜底内容，配置 MINIMAX_API_KEY 后可生成真实内容。")
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def cmd_due(args: argparse.Namespace, store: Store) -> int:
    now = utcnow()
    rows = store.list_due(now=now, limit=args.limit, bank=args.bank or None)
    if not rows:
        print("今天没有到期的单词。")
        return 0
    print(f"到期单词 {len(rows)} 个：")
    for word, state in rows:
        due = state.due or "未安排"
        print(f"  {word.term:<16} {word.meaning:<20} D={state.difficulty:<5} S={state.stability:<6} due={due}")
    return 0


def cmd_review(args: argparse.Namespace, store: Store) -> int:
    word = store.get_word(args.term)
    if not word:
        print(f"未找到单词：{args.term}，请先 import")
        return 1
    state = store.get_state(args.term)
    if state is None:
        state = MemoryState(word_id=word.id)
    now = utcnow()
    rating: int = args.rating
    confusion: float = args.confusion
    correctness: Optional[float] = None
    hint = ""
    source = "user"

    if args.answer:
        grade = _client(store).grade_answer(
            word.term, word.meaning, args.answer, context=word.note
        )
        correctness = grade["correctness"]
        confusion = grade["confusion"]
        hint = grade.get("hint", "")
        rating = calibrate_rating(correctness, confusion)
        source = "llm"
        print(
            f"LLM 评分：正确度={correctness:.2f} 混淆度={confusion:.2f} "
            f"→ 采用 rating={rating}"
        )
        if hint:
            print(f"提示：{hint}")
        if grade.get("offline"):
            print("（离线兜底评分，建议自行核对）")

    scheduler = Scheduler(SchedulerConfig())
    interval_before = scheduler.next_interval(state) if state.reps else 0.0
    result = scheduler.review(
        state, rating, now=now, confusion=confusion, source=source
    )
    store.save_state(state)
    store.add_log(
        ReviewLog(
            word_id=word.id,
            reviewed_at=iso(now),
            rating=rating,
            correctness=correctness,
            confusion=confusion,
            interval_before=interval_before,
            interval_after=result.interval_days,
            source=source,
        )
    )
    label = {1: "Again", 2: "Hard", 3: "Good", 4: "Easy"}[rating]
    print(
        f"已记录 {word.term} [{label}]：复习前预测保留率 R={result.retention_before:.2f}，"
        f"难度 D={state.difficulty:.2f}，稳定性 S={state.stability:.2f} 天"
    )
    print(f"下次复习：{state.due}（间隔 {result.interval_days} 天）")
    return 0


def cmd_stats(args: argparse.Namespace, store: Store) -> int:
    for key, value in store.stats().items():
        print(f"{key:<10} {value}")
    return 0


def cmd_demo(args: argparse.Namespace, store: Store) -> int:
    """独立临时库演示：用同一批词展示成功延长间隔、遗忘缩短间隔。"""
    fd, path = tempfile.mkstemp(prefix="leximemo_demo_", suffix=".db")
    os.close(fd)
    try:
        demo = Store(path)
        for term, meaning in [
            ("abundant", "丰富的，充裕的"),
            ("plentiful", "充足的，大量的"),
            ("affect", "影响（动词）"),
            ("effect", "结果，影响（名词）"),
        ]:
            demo.add_word(Word(id=term.lower(), term=term, meaning=meaning))

        scheduler = Scheduler(SchedulerConfig())
        now = utcnow()
        sequence = [
            ("abundant", 3, 0.0, "首次 Good"),
            ("abundant", 4, 0.0, "到期后 Easy"),
            ("abundant", 1, 0.6, "高混淆下遗忘"),
            ("abundant", 3, 0.1, "重新回忆 Good"),
        ]
        print("=== 记忆曲线演示（同一单词连续四次复习）===")
        for term, rating, confusion, note in sequence:
            state = demo.get_state(term)
            result = scheduler.review(
                state, rating, now=now, confusion=confusion, source="demo"
            )
            demo.save_state(state)
            label = {1: "Again", 2: "Hard", 3: "Good", 4: "Easy"}[rating]
            print(
                f"{note:<14} [{label}] R_before={result.retention_before:<6} "
                f"D={state.difficulty:<6} S={state.stability:<7} 下次间隔={result.interval_days} 天"
            )
            now = now + timedelta(days=max(result.interval_days, 0.1))

        grade = _client(demo).enrich("abundant", "丰富的，充裕的")
        print("\n=== LLM 内容生成（无 Key 时自动降级）===")
        print(json.dumps(grade, ensure_ascii=False, indent=2))
        print(f"\n演示结束，临时数据库已清理。真实数据库未改动：{store.path}")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="leximemo", description="可调记忆曲线 + MiniMax 辅助的单词记忆系统"
    )
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认用户主目录 .leximemo/leximemo.db）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="初始化数据库")

    p_import = sub.add_parser("import", help="从 CSV 导入单词")
    p_import.add_argument("csv", help="CSV 路径，列：term,meaning,phonetic,tags")
    p_import.add_argument("--bank", help="归入指定词库 id（可用 banks 命令查看）")

    sub.add_parser("banks", help="列出/导入内置词库（CET4/CET6/雅思/托福/考研/GRE）")

    p_retire = sub.add_parser("retire", help="太简单：永久移出复习队列")
    p_retire.add_argument("term")
    p_retire.add_argument("--restore", action="store_true", help="恢复该词的复习")

    p_enrich = sub.add_parser("enrich", help="用 MiniMax 生成例句/助记/易混词")
    p_enrich.add_argument("term")
    p_enrich.add_argument("--refresh", action="store_true", help="忽略缓存重新生成")

    p_due = sub.add_parser("due", help="列出今天到期的单词")
    p_due.add_argument("--limit", type=int, default=50)
    p_due.add_argument("--bank", help="只看指定词库")

    p_review = sub.add_parser("review", help="记录一次复习")
    p_review.add_argument("term")
    p_review.add_argument("rating", type=int, choices=[1, 2, 3, 4], help="1=Again 2=Hard 3=Good 4=Easy")
    p_review.add_argument("--answer", help="你的中文回忆；提供时由 LLM 评分并校准 rating")
    p_review.add_argument("--confusion", type=float, default=0.0, help="手动指定语义混淆度 0-1")

    sub.add_parser("stats", help="查看统计")
    sub.add_parser("demo", help="运行可复现的调度器演示（使用临时库）")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store = Store(resolve_db_path(args.db, legacy="leximemo.db"))
    handlers = {
        "init-db": cmd_init_db,
        "import": cmd_import,
        "banks": cmd_banks,
        "retire": cmd_retire,
        "enrich": cmd_enrich,
        "due": cmd_due,
        "review": cmd_review,
        "stats": cmd_stats,
        "demo": cmd_demo,
    }
    return handlers[args.command](args, store)


if __name__ == "__main__":
    sys.exit(main())
