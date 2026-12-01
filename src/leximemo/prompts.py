"""MiniMax 提示词模板。要求模型只输出 JSON，便于稳定解析。"""
from __future__ import annotations

import json
from typing import Any, Dict, List


def _json_schema_example() -> str:
    return json.dumps(
        {
            "sentence": "一句自然、短小、能体现该词用法的英文例句",
            "translation": "例句的中文翻译",
            "mnemonic": "有趣的中文助记，拆解词根词缀或联想，不超过 40 字",
            "collocations": ["常见搭配1", "常见搭配2"],
            "confusable": ["最容易混淆的近义词1", "最容易混淆的近义词2"],
        },
        ensure_ascii=False,
    )


def enrich_messages(term: str, meaning: str, phonetic: str = "") -> List[Dict[str, str]]:
    system = (
        "你是一位专业的英语词汇教师。只输出一个合法的 JSON 对象，不要输出 Markdown 代码块，"
        "不要输出任何解释。字段格式如下：" + _json_schema_example()
    )
    user = (
        f"单词：{term}\n释义：{meaning}\n音标：{phonetic or '未知'}\n"
        "请为这个单词生成学习内容。confusable 只列最易混的 1-3 个英文单词。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _grade_schema_example() -> str:
    return json.dumps(
        {
            "correctness": 0.82,
            "confusion": 0.45,
            "hint": "一句话点评，指出与易混词的区别；若回答正确就简短鼓励。",
        },
        ensure_ascii=False,
    )


def grade_messages(
    term: str,
    meaning: str,
    user_answer: str,
    context: str = "",
) -> List[Dict[str, str]]:
    system = (
        "你是严格的英语词汇评测器。判断用户的中文回答是否准确表达了目标词的含义，"
        "并评估是否与易混词发生混淆。只输出一个合法的 JSON 对象，不要 Markdown，不要解释。"
        "correctness 和 confusion 都是 0 到 1 的小数。字段格式如下："
        + _grade_schema_example()
    )
    parts = [
        f"目标单词：{term}",
        f"标准释义：{meaning}",
        f"用户回答：{user_answer}",
    ]
    if context:
        parts.append(f"学习语境（可选参考）：{context[:500]}")
    parts.append("请评分。")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(parts)},
    ]


def fallback_enrich(term: str, meaning: str) -> Dict[str, Any]:
    """无 Key / 网络失败时的确定性兜底内容。"""
    return {
        "sentence": f"This is a useful example with the word {term}.",
        "translation": f"（离线兜底）这是包含 {term} 的示例句；请结合释义“{meaning}”自行造句。",
        "mnemonic": "离线模式：未生成助记，填入 API Key 后可获得个性化助记。",
        "collocations": [],
        "confusable": [],
        "offline": True,
    }


def fallback_grade() -> Dict[str, Any]:
    return {
        "correctness": 0.7,
        "confusion": 0.0,
        "hint": "离线兜底评分：默认视为基本正确，建议自行核对释义。",
        "offline": True,
    }
