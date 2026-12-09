"""leximemo 本地网页版：仅监听 127.0.0.1，Key 只留在服务端。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Tuple
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from leximemo.banks import bank_options, sync_builtin_banks  # noqa: E402
from leximemo.llm import MiniMaxClient  # noqa: E402
from leximemo.models import MemoryState, ReviewLog, iso, parse_iso, utcnow  # noqa: E402
from leximemo.scheduler import (  # noqa: E402
    PARAM_SPECS, Scheduler, calibrate_rating, default_config_dict, normalize_config,
)
from leximemo.storage import Store, resolve_db_path  # noqa: E402
from leximemo.tts import MiniMaxTTS, TTSError  # noqa: E402


def _tts(store):
    return MiniMaxTTS(cache=store, dotenv_path=str(ROOT / ".env"))


def _client(store):
    """显式指向项目内的 .env，避免受启动目录影响。"""
    return MiniMaxClient(cache=store, dotenv_path=str(ROOT / ".env"))


HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>leximemo · 背单词</title>
<style>
  :root { color-scheme: light; --bg:#f6f7f9; --card:#fff; --line:#e3e6eb; --ink:#1f2430; --muted:#6b7280; --accent:#2563eb; --warn:#dc2626; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--ink); }
  header { padding:18px 24px; background:#fff; border-bottom:1px solid var(--line); display:flex; align-items:center; gap:16px; }
  header h1 { font-size:18px; margin:0; }
  header .stats { margin-left:auto; color:var(--muted); font-size:13px; }
  main { max-width:860px; margin:24px auto; padding:0 16px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px 20px; margin-bottom:14px; }
  .term { font-size:22px; font-weight:650; }
  .meaning { color:var(--muted); margin-top:4px; }
  .meta { font-size:12px; color:var(--muted); margin-top:6px; }
  input[type=text] { width:100%; padding:9px 11px; border:1px solid var(--line); border-radius:8px; margin-top:12px; font-size:14px; }
  .answer-line { display:flex; gap:8px; align-items:flex-end; margin-top:12px; }
  .answer-line input[type=text] { flex:1; margin-top:0; }
  button.judge { background:var(--accent); color:#fff; border-color:var(--accent); }
  button.judge:hover, button.judge:disabled { color:#fff; opacity:.75; }
  .hint button.next-card { display:block; margin-top:10px; background:var(--accent); color:#fff; border-color:var(--accent); }
  .hint button.next-card:hover { color:#fff; opacity:.85; }
  .row { display:flex; gap:8px; margin-top:10px; flex-wrap:wrap; }
  button { border:1px solid var(--line); background:#fff; border-radius:8px; padding:8px 14px; cursor:pointer; font-size:14px; }
  button:hover { border-color:var(--accent); color:var(--accent); }
  button.r1 { color:var(--warn); }
  button.r4 { color:#059669; }
  .hint { margin-top:10px; font-size:13px; color:#374151; background:#f3f4f6; padding:9px 11px; border-radius:8px; white-space:pre-wrap; }
  .empty { text-align:center; color:var(--muted); padding:48px 0; }
  .note { font-size:13px; color:var(--muted); margin-top:8px; }
  .setting { display:flex; align-items:center; gap:6px; font-size:13px; color:var(--muted); }
  .setting input { width:64px; padding:6px 8px; border:1px solid var(--line); border-radius:8px; }
  .setting button { padding:6px 10px; font-size:12px; }
  button small { font-size:11px; opacity:.65; margin-left:3px; }
  .guide { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:12px 16px; margin-bottom:16px; font-size:13px; }
  .guide summary { cursor:pointer; color:var(--accent); font-weight:600; }
  .guide ul { margin:10px 0 0; padding-left:20px; line-height:1.8; }
  .tag { font-size:11px; background:#eef2ff; color:#4338ca; padding:2px 7px; border-radius:6px; margin-left:6px; }
  button.mini { padding:4px 9px; font-size:12px; margin-right:6px; }
  button.speak { display:inline-flex; align-items:center; justify-content:center; vertical-align:middle; }
  .setting select { padding:6px 8px; border:1px solid var(--line); border-radius:8px; font-size:12px; max-width:150px; background:#fff; }
  button.mastered { color:#64748b; border-style:dashed; }
  button.mastered:hover { color:#0f766e; border-color:#0f766e; }
  .retired-list { display:flex; flex-wrap:wrap; gap:8px; margin-top:10px; }
  .retired-item { font-size:12px; background:#f1f5f9; padding:5px 9px; border-radius:8px; }
  .retired-item button { padding:2px 7px; font-size:11px; margin-left:5px; }
  .tune-grid { display:grid; grid-template-columns:1fr 1fr; gap:12px 20px; margin-top:12px; }
  @media (max-width:640px){ .tune-grid { grid-template-columns:1fr; } }
  .tune-field { background:#f8fafc; border:1px solid var(--line); border-radius:9px; padding:10px 12px; }
  .tune-field label { display:block; font-size:13px; font-weight:600; }
  .tune-field .desc { font-size:11px; color:var(--muted); line-height:1.5; margin:5px 0 7px; min-height:32px; }
  .tune-field .input-line { display:flex; align-items:center; gap:8px; }
  .tune-field input[type=number], .tune-field select { width:92px; padding:5px 7px; border:1px solid var(--line); border-radius:7px; font-size:13px; background:#fff; }
  .tune-field select { width:100%; }
  .tune-field .def { font-size:11px; color:var(--muted); }
  .tune-actions { display:flex; gap:8px; align-items:center; margin-top:14px; }
  .tune-actions button.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
  .tune-actions button.primary:hover { color:#fff; filter:brightness(.95); }
  .tune-status { font-size:12px; color:var(--muted); margin-left:4px; }
  .badge-custom { font-size:11px; background:#fef3c7; color:#92400e; padding:2px 7px; border-radius:6px; margin-left:8px; }
</style>
</head>
<body>
<header>
  <h1>leximemo</h1>
  <div class="setting">
    <label for="bankSelect">词库</label>
    <select id="bankSelect" title="选择要背的词库" onchange="saveBank()"></select>
  </div>
  <div class="setting">
    <label for="dailyLimit">每天新词</label>
    <input type="number" id="dailyLimit" min="0" max="500" value="10">
    <button onclick="saveLimit()" title="保存每天最多引入多少个新词">保存</button>
  </div>
  <span class="stats" id="stats">加载中…</span>
</header>
<main>
  <details class="guide">
    <summary>评分按钮是什么意思？点这里看说明</summary>
    <ul>
      <li><b>结果里的 R / D / S</b>：R 是回忆率（复习前能想起这个词的把握，越接近 1 越容易），D 是难度（越高越难记），S 是稳定性（大约多久后会开始遗忘，越大间隔越长）；三者一起决定下次复习时间。</li>
      <li><b>中文回忆 + 提交判断</b>：在输入框写下你回忆出的中文意思，点「提交判断 →」，LLM 会判断正确度与混淆度并自动决定复习间隔；结果会一直保留在卡片上，看完点「继续下一个 →」再进入下一批。写回忆时四个手动按钮会暂停使用，清空输入框即可恢复。</li>
      <li><b>忘了 Again</b>：不写回忆时的手动评分——完全没印象，稳定性大幅下降，明天附近再见。</li>
      <li><b>吃力 Hard</b>：想了很久才想起来，间隔小幅增加。</li>
      <li><b>记住 Good</b>：正常回忆，按你的记忆曲线推进。</li>
      <li><b>轻松 Easy</b>：秒答且会用，间隔大幅拉长。</li>
      <li><b>喇叭图标</b>：点击调用 MiniMax 语音模型朗读单词，生成的音频会缓存，之后播放不再计费。</li>
      <li><b>显示释义</b>：单词含义默认隐藏，点一下才展开，避免直接看答案。</li>
      <li><b>LLM 例句/助记</b>：调用 MiniMax 生成例句、翻译、助记和易混词，结果会缓存。</li>
      <li><b>词库下拉框</b>：切换大学英语四/六级、雅思、托福、考研、GRE 等内置词库；「全部词库」混合所有。</li>
      <li><b>太简单 · 不再复习</b>：确认后把这个词永久移出复习队列，不再出现在待背列表；可在下方「已永久移除」里恢复。</li>
    </ul>
  </details>
  <details class="guide" id="tuneBox">
    <summary>记忆曲线控制台 — 自定义复习节奏<span id="tuneBadge"></span></summary>
    <div id="tuneGrid" class="tune-grid"></div>
    <div class="tune-actions">
      <button class="primary" onclick="saveScheduler()">保存设置</button>
      <button onclick="resetScheduler()" title="把所有参数恢复到系统默认值">恢复默认值</button>
      <span class="tune-status" id="tuneStatus"></span>
    </div>
    <div class="note">修改参数后对之后的复习立即生效；已经排好的到期时间不会回退重算。</div>
  </details>
  <details class="guide" id="retiredBox" hidden>
    <summary>已永久移除的单词（<span id="retiredCount">0</span> 个）— 点此展开 / 恢复</summary>
    <div class="retired-list" id="retiredList"></div>
  </details>
  <div id="list"><div class="empty">正在读取到期单词…</div></div>
</main>
<script>
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const limitInput = () => document.getElementById('dailyLimit');
const bankSelect = () => document.getElementById('bankSelect');

function fillBanks(state) {
  const sel = bankSelect();
  const current = sel.value || state.settings.active_bank || '';
  sel.innerHTML = state.banks.map(b =>
    `<option value="${esc(b.id)}">${esc(b.name)}（${b.count}）</option>`).join('');
  sel.value = current;
}

function fillRetired(state) {
  const box = document.getElementById('retiredBox');
  box.hidden = !(state.retired && state.retired.length);
  document.getElementById('retiredCount').textContent = state.retired.length;
  document.getElementById('retiredList').innerHTML = state.retired.map(t =>
    `<span class="retired-item">${esc(t)}<button title="恢复这个词的复习" onclick="restoreWord('${esc(t)}')">恢复</button></span>`
  ).join('');
}

function fillScheduler(state) {
  const sched = state.scheduler;
  if (!sched) return;
  const cfg = sched.config, specs = sched.specs || [];
  document.getElementById('tuneBadge').innerHTML = sched.custom
    ? '<span class="badge-custom">已自定义</span>' : '';
  document.getElementById('tuneGrid').innerHTML = specs.map(s => {
    let input;
    if (s.kind === 'choice') {
      input = `<select data-key="${s.key}">` + s.choices.map(o =>
        `<option value="${esc(o.value)}"${String(cfg[s.key]) === o.value ? ' selected' : ''}>${esc(o.label)}</option>`
      ).join('') + `</select>`;
    } else {
      input = `<div class="input-line"><input type="number" data-key="${s.key}" min="${s.min}" max="${s.max}" step="${s.step}" value="${esc(cfg[s.key])}"><span class="def">默认 ${esc(s.min)}–${esc(s.max)}</span></div>`;
    }
    return `<div class="tune-field"><label>${esc(s.label)}</label><div class="desc">${esc(s.desc)}</div>${input}</div>`;
  }).join('');
}

function readScheduler() {
  const out = {};
  document.querySelectorAll('#tuneGrid [data-key]').forEach(el => {
    const key = el.dataset.key;
    out[key] = el.tagName === 'SELECT' ? el.value : (el.value === '' ? null : Number(el.value));
  });
  return out;
}

function tuneMsg(text) {
  document.getElementById('tuneStatus').textContent = text;
}

async function saveScheduler() {
  tuneMsg('保存中…');
  const res = await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({scheduler_config: readScheduler()})});
  const data = await res.json();
  if (!data.ok) { tuneMsg('保存失败：' + (data.message || '未知错误')); return; }
  tuneMsg((data.fixed && data.fixed.length ? '已修正：' + data.fixed.join('；') : '已保存') );
  await load();
}

async function resetScheduler() {
  if (!confirm('确定把所有记忆曲线参数恢复为默认值吗？')) return;
  await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({reset_scheduler: true})});
  tuneMsg('已恢复默认值');
  await load();
}

async function load() {
  const state = await (await fetch('/api/state')).json();
  const input = limitInput();
  if (document.activeElement !== input) input.value = state.settings.daily_new_limit;
  fillBanks(state);
  fillRetired(state);
  fillScheduler(state);
  document.getElementById('stats').textContent =
    `词库 ${bankSelect().selectedOptions[0]?.text || '全部'} · 单词 ${state.stats.active}`
    + ` · 待背 ${state.stats.queue}（复习 ${state.stats.queue_review} / 新词 ${state.stats.queue_new}）`
    + ` · 今日新词 ${state.stats.new_today}/${state.settings.daily_new_limit}`
    + ` · 已移除 ${state.stats.retired} · LLM ${state.llm}`;
  const list = document.getElementById('list');
  if (!state.due.length) {
    list.innerHTML = `<div class="empty">当前词库今天没有待背单词 🎉（新词 ${state.stats.new_today}/${state.settings.daily_new_limit}）</div>`;
    return;
  }
  list.innerHTML = state.due.map(w => `
    <div class="card" id="w-${esc(w.term)}">
      <div class="term">
        <button class="mini speak" title="听发音（MiniMax）" aria-label="听发音" onclick="speak('${esc(w.term)}',this)">
          <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true">
            <path d="M4 9v6h4l5 4V5L8 9H4z"></path>
            <path d="M16.5 12a4.5 4.5 0 0 0-2.5-4.03v8.06A4.5 4.5 0 0 0 16.5 12z"></path>
            <path d="M14 3.23v2.06a7 7 0 0 1 0 13.42v2.06a9 9 0 0 0 0-17.54z"></path>
          </svg>
        </button>
        ${esc(w.term)} <span class="tag">${esc(w.kind)}</span> <span class="meta">${esc(w.phonetic)}</span>
      </div>
      <div class="row"><button class="mini" onclick="reveal(this)">显示释义</button></div>
      <div class="meaning" hidden>${esc(w.meaning)}</div>
      <div class="meta">难度 D=${esc(w.difficulty)} · 稳定性 S=${esc(w.stability)} 天 · 上次间隔 ${esc(w.interval)} 天</div>
      <div class="answer-line">
        <input type="text" class="answer" placeholder="写下你的中文回忆（可选，填了点右侧提交判断）">
        <button class="judge" title="提交中文回忆，让 LLM 判断正确度与混淆度并据此安排复习" onclick="judge('${esc(w.term)}',this)">提交判断 →</button>
      </div>
      <div class="row">
        <button class="r1" title="完全没印象，明天附近再见" onclick="review('${esc(w.term)}',1)">忘了 <small>Again</small></button>
        <button title="想了很久才想起来，间隔小幅增加" onclick="review('${esc(w.term)}',2)">吃力 <small>Hard</small></button>
        <button title="正常回忆，按记忆曲线推进" onclick="review('${esc(w.term)}',3)">记住 <small>Good</small></button>
        <button class="r4" title="秒答且会用，大幅拉长间隔" onclick="review('${esc(w.term)}',4)">轻松 <small>Easy</small></button>
        <button title="调用 MiniMax 生成例句、助记和易混词" onclick="enrich('${esc(w.term)}',this)">LLM 例句/助记</button>
      </div>
      <div class="row">
        <button class="mastered" title="这个词太简单：确认后永久移出复习队列，不再出现；可在下方恢复" onclick="retireWord('${esc(w.term)}')">太简单 · 不再复习</button>
      </div>
      <div class="hint" hidden></div>
    </div>`).join('');
}

function reveal(btn) {
  const card = btn.closest('.card');
  const meaning = card.querySelector('.meaning');
  meaning.hidden = !meaning.hidden;
  btn.textContent = meaning.hidden ? '显示释义' : '隐藏释义';
}

async function speak(term, btn) {
  const original = btn.innerHTML;
  btn.textContent = '生成中…'; btn.disabled = true;
  try {
    const res = await fetch('/api/audio?term=' + encodeURIComponent(term));
    if (!res.ok) throw new Error('MiniMax 发音失败');
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    const cleanup = () => { URL.revokeObjectURL(url); btn.innerHTML = original; btn.disabled = false; };
    audio.onended = cleanup;
    audio.onerror = () => { cleanup(); alert('音频播放失败'); };
    await audio.play();
  } catch (e) {
    btn.innerHTML = original; btn.disabled = false;
    if ('speechSynthesis' in window) {
      const u = new SpeechSynthesisUtterance(term);
      u.lang = 'en-US'; u.rate = 0.9;
      speechSynthesis.speak(u);
    } else {
      alert('无法播放发音：' + e.message);
    }
  }
}

async function saveBank() {
  await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({active_bank: bankSelect().value})});
  await load();
}

async function retireWord(term) {
  if (!confirm(`确定「${term}」太简单、永久不再复习吗？之后可在页面底部恢复。`)) return;
  await fetch('/api/retire', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({term})});
  await load();
}

async function restoreWord(term) {
  await fetch('/api/restore', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({term})});
  await load();
}

async function saveLimit() {
  const n = parseInt(limitInput().value, 10);
  if (!Number.isFinite(n) || n < 0 || n > 500) { alert('请输入 0 到 500 的整数'); return; }
  await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({daily_new_limit: n})});
  await load();
}

async function review(term, rating) {
  const card = document.getElementById('w-' + term);
  const answer = card.querySelector('.answer').value.trim();
  if (answer) {
    alert('你已经写了中文回忆。请点右侧「提交判断」让 LLM 评分；如果想自己手动评分，请先清空输入框。');
    return;
  }
  const res = await fetch('/api/review', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({term, rating, answer:''})});
  const data = await res.json();
  const hint = card.querySelector('.hint');
  hint.hidden = false;
  hint.textContent = data.message + (data.hint ? '\n' + data.hint : '');
  setTimeout(load, 900);
}

async function judge(term, btn) {
  const card = document.getElementById('w-' + term);
  const input = card.querySelector('.answer');
  const answer = input.value.trim();
  if (!answer) {
    alert('请先在输入框写下你的中文回忆，再提交判断。');
    input.focus();
    return;
  }
  btn.textContent = '判断中…'; btn.disabled = true;
  const res = await fetch('/api/review', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({term, rating:3, answer})});
  const data = await res.json();
  const hint = card.querySelector('.hint');
  hint.hidden = false;
  hint.textContent = data.message + (data.hint ? '\n' + data.hint : '') || data.message;
  // 结果常驻，不自动刷新；读完由用户点「继续」再进入下一批
  card.querySelectorAll('input, button').forEach(el => el.disabled = true);
  const next = document.createElement('button');
  next.className = 'next-card';
  next.textContent = '继续下一个 →';
  next.onclick = () => load();
  hint.appendChild(next);
}

async function enrich(term, btn) {
  btn.textContent = '生成中…'; btn.disabled = true;
  const res = await fetch('/api/enrich', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({term})});
  const data = await res.json();
  const card = document.getElementById('w-' + term);
  const hint = card.querySelector('.hint');
  hint.hidden = false;
  hint.textContent = data.sentence + '\n' + data.translation + '\n助记：' + data.mnemonic + '\n易混：' + (data.confusable||[]).join(', ');
  btn.textContent = 'LLM 例句/助记'; btn.disabled = false;
}

load();
</script>
</body>
</html>
"""


def _daily_limit(store) -> int:
    try:
        value = int(store.get_setting("daily_new_limit", "10"))
    except (TypeError, ValueError):
        value = 10
    return max(0, min(500, value))


def _effective_config(store) -> Tuple[dict, bool]:
    """返回 (当前生效配置, 是否为用户自定义)。未保存过则为默认值。"""
    raw = store.get_scheduler_config()
    if raw is None:
        return default_config_dict(), False
    config, _ = normalize_config(raw)
    return asdict(config), True


def _active_bank(store) -> str:
    """返回当前词库 id；空串表示全部词库。无效值回退为全部。"""
    bank = (store.get_setting("active_bank", "") or "").strip()
    if bank and not any(b["id"] == bank for b in store.list_banks()):
        return ""
    return bank


def _audio(server, term: str) -> bytes:
    store = server.store
    word = store.get_word(term)
    if not word:
        raise TTSError(f"未找到单词：{term}")
    return _tts(store).synthesize(word.term)


def _state(server) -> dict:
    store = server.store
    now = utcnow()
    limit = _daily_limit(store)
    bank = _active_bank(store)
    new_today = store.count_new_words_today()
    rows = store.list_due(now=now, limit=200, bank=bank or None)
    review_rows = [(w, s) for w, s in rows if s.due is not None]
    new_rows = [(w, s) for w, s in rows if s.due is None]
    remaining = max(0, limit - new_today)
    selected = review_rows + new_rows[:remaining]

    due = []
    for word, st in selected:
        due.append({
            "term": word.term,
            "meaning": word.meaning,
            "phonetic": word.phonetic,
            "difficulty": st.difficulty,
            "stability": st.stability,
            "interval": st.stability,
            "due": st.due,
            "kind": "复习" if st.due is not None else "新词",
        })
    stats = store.stats()
    stats.update({
        "queue": len(selected),
        "queue_review": len(review_rows),
        "queue_new": min(len(new_rows), remaining),
        "new_today": new_today,
        "llm": "在线" if _client(store).available else "离线兜底",
    })
    config, custom = _effective_config(store)
    return {
        "stats": stats,
        "settings": {"daily_new_limit": limit, "active_bank": bank},
        "scheduler": {"config": config, "custom": custom, "specs": PARAM_SPECS},
        "banks": bank_options(store),
        "retired": [w.term for w in store.list_retired()],
        "due": due,
        "now": iso(now),
    }


def _review(server, payload: dict) -> dict:
    store = server.store
    term = str(payload.get("term", "")).strip()
    word = store.get_word(term)
    if not word:
        return {"ok": False, "message": f"未找到单词：{term}"}
    state = store.get_state(term) or MemoryState(word_id=word.id)
    now = utcnow()
    rating = int(payload.get("rating", 3))
    answer = str(payload.get("answer", "")).strip()
    confusion = 0.0
    correctness = None
    hint = ""
    source = "user"
    if answer:
        grade = _client(store).grade_answer(
            word.term, word.meaning, answer, context=word.note
        )
        correctness = grade["correctness"]
        confusion = grade["confusion"]
        hint = grade.get("hint", "")
        rating = calibrate_rating(correctness, confusion)
        source = "llm"
    config_raw, _ = _effective_config(store)
    config, _fixed = normalize_config(config_raw)
    scheduler = Scheduler(config)
    before = scheduler.next_interval(state) if state.reps else 0.0
    result = scheduler.review(state, rating, now=now, confusion=confusion, source=source)
    store.save_state(state)
    store.add_log(ReviewLog(
        word_id=word.id, reviewed_at=iso(now), rating=rating,
        correctness=correctness, confusion=confusion,
        interval_before=before, interval_after=result.interval_days, source=source,
    ))
    label = {1: "忘了", 2: "吃力", 3: "记住", 4: "轻松"}[rating]
    return {
        "ok": True,
        "message": f"已记录 [{label}] · 回忆率R={result.retention_before:.2f} · 难度D={state.difficulty:.2f} "
                   f"· 稳定性S={state.stability:.2f}天 · 下次 {result.interval_days} 天后",
        "hint": ("LLM 评分：正确度 %s / 混淆度 %s。%s" % (
            f"{correctness:.2f}", f"{confusion:.2f}", hint)) if correctness is not None else "",
    }


def _enrich(server, payload: dict) -> dict:
    store = server.store
    term = str(payload.get("term", "")).strip()
    word = store.get_word(term)
    if not word:
        return {"ok": False, "message": f"未找到单词：{term}"}
    data = _client(store).enrich(
        word.term, word.meaning, word.phonetic, refresh=bool(payload.get("refresh"))
    )
    store.set_note(term, json.dumps(data, ensure_ascii=False))
    data["ok"] = True
    return data


def _retire(server, payload: dict) -> dict:
    term = str(payload.get("term", "")).strip()
    ok = server.store.set_retired(term, True)
    return {"ok": ok, "message": f"已永久移除：{term}" if ok else f"未找到单词：{term}"}


def _restore(server, payload: dict) -> dict:
    term = str(payload.get("term", "")).strip()
    ok = server.store.set_retired(term, False)
    return {"ok": ok, "message": f"已恢复：{term}" if ok else f"未找到单词：{term}"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 静默，避免刷屏

    def _send(self, body: bytes, content_type: str, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict, status: int = 200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", status)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            self._send(HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(_state(self.server))
        elif path == "/api/audio":
            query = parse_qs(urlparse(self.path).query)
            term = (query.get("term") or [""])[0]
            if not term:
                self._json({"error": "缺少 term 参数"}, 400)
                return
            try:
                audio = _audio(self.server, term)
            except TTSError as exc:
                self._json({"error": str(exc)}, 503)
                return
            self._send(audio, "audio/mpeg")
        elif path == "/api/settings":
            config, custom = _effective_config(self.server.store)
            self._json({
                "daily_new_limit": _daily_limit(self.server.store),
                "active_bank": _active_bank(self.server.store),
                "scheduler": {"config": config, "custom": custom, "specs": PARAM_SPECS},
                "banks": bank_options(self.server.store),
            })
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}
        if path == "/api/review":
            self._json(_review(self.server, payload))
        elif path == "/api/enrich":
            self._json(_enrich(self.server, payload))
        elif path == "/api/retire":
            self._json(_retire(self.server, payload))
        elif path == "/api/restore":
            self._json(_restore(self.server, payload))
        elif path == "/api/settings":
            store = self.server.store
            result = {"ok": True}
            if "daily_new_limit" in payload:
                try:
                    value = int(payload.get("daily_new_limit", 10))
                except (TypeError, ValueError):
                    value = 10
                value = max(0, min(500, value))
                store.set_setting("daily_new_limit", str(value))
                result["daily_new_limit"] = value
            if "active_bank" in payload:
                bank = str(payload.get("active_bank") or "").strip()
                if bank and not any(b["id"] == bank for b in store.list_banks()):
                    bank = ""
                store.set_setting("active_bank", bank)
                result["active_bank"] = bank
            if payload.get("reset_scheduler"):
                store.reset_scheduler_config()
                result["scheduler_reset"] = True
                result["scheduler"] = {"config": default_config_dict(), "custom": False,
                                       "specs": PARAM_SPECS}
            elif "scheduler_config" in payload:
                raw = payload.get("scheduler_config")
                if not isinstance(raw, dict):
                    self._json({"ok": False, "message": "配置格式无效"}, 400)
                    return
                config, fixed = normalize_config(raw)
                store.set_scheduler_config(asdict(config))
                result["fixed"] = fixed
                result["scheduler"] = {"config": asdict(config), "custom": True,
                                       "specs": PARAM_SPECS}
            self._json(result)
        else:
            self._json({"error": "not found"}, 404)


def main():
    ap = argparse.ArgumentParser(description="启动 leximemo 本地网页版")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    ap.add_argument("--db", default=None,
                    help="数据库路径；默认在用户主目录 .leximemo/leximemo.db，并自动迁移项目内旧库")
    args = ap.parse_args()

    db_path = resolve_db_path(args.db, legacy=str(ROOT / "leximemo.db"))
    store = Store(db_path)
    added = sync_builtin_banks(store)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.store = store
    print(f"leximemo 已启动：http://{args.host}:{args.port}", flush=True)
    print(f"数据库：{db_path} · 到期单词：{store.stats()['due']}", flush=True)
    if added:
        print("内置词库本次导入：" + ", ".join(f"{k}={v}" for k, v in added.items()), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
