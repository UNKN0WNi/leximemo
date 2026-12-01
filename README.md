# leximemo

> 一个可自己调参的英语单词记忆系统内核，用 MiniMax LLM 补上传统记忆曲线缺失的「语义语境」和「主观评分」。

很多背单词软件的问题不在「复习间隔」本身，而在于：

1. 曲线写死在代码里（1 天 / 2 天 / 4 天 / 7 天……），你无法按自己的遗忘速度改；
2. 只按「认识 / 不认识」二值判断，忽略了 `abundant` 和 `plentiful` 这类**近义词干扰**；
3. 卡片只有「单词 → 释义」，缺少**例句、语境、助记**，记住的是孤立符号而不是可用词汇；
4. 评分依赖用户自评，容易「假性熟悉」。

`leximemo` 把「排期」和「内容/评分」拆开：

- **排期层**：本地运行的 DSR/FSRS 风格调度器，所有衰减系数、目标保留率、难度权重都暴露成参数；
- **智能层**：MiniMax LLM 负责生成例句/助记/干扰项，并对用户的回忆答案做细粒度评分，评分结果再回流到调度器。

---

## 三条可选方案

| 方案 | 核心机制 | 优点 | 代价 | 适合谁 |
| --- | --- | --- | --- | --- |
| **A. 纯本地可调曲线** | FSRS/DSR：难度 D、稳定性 S、可提取性 R，指数/幂律遗忘可选 | 完全离线、零成本、数据私有；参数全部可改 | 不理解语义混淆，例句要自己录 | 想要「完全掌控算法」的人 |
| **B. FSRS + LLM 语义干扰因子（推荐）** | A 的基础上，用 LLM 给近义词混淆度打分，动态压低 S、抬高 D | 解决「认识但用错」；例句/助记自动生成 | 每次生成需少量 token，需缓存 | 大多数人，成本与效果平衡 |
| **C. LLM 导师主导** | LLM 动态出情境题、判分、解释；SRS 只负责决定何时出现 | 最个性化，最接近真人老师 | token 消耗高、响应依赖网络 | 高强度冲刺、愿意付费 |

本仓库默认实现 **方案 B**，并且可以一键退化成方案 A（不填 API Key 即走离线兜底内容）。

### 方案 B 的数据流

```mermaid
flowchart LR
    A[导入单词] --> B(本地调度器<br/>D/S/R 状态)
    B --> C{今天到期?}
    C -->|否| Z[跳过]
    C -->|是| D[LMiniMax 生成<br/>例句/助记/干扰项]
    D --> E[用户作答]
    E --> F[MiniMax 细粒度评分<br/>correctness / confusion]
    F --> G[更新 D、S<br/>计算下次 due]
    G --> B
```

---

## 快速开始

```bash
cd leximemo
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .

# 方案 A：不配 Key 也能跑（使用内置兜底例句）
python -m leximemo.cli init-db
python -m leximemo.cli banks              # 列出并导入内置词库
python -m leximemo.cli due --bank ielts   # 只看雅思词库
python -m leximemo.cli import examples/words.csv   # 可选：导入自定义词库
python -m leximemo.cli due
python -m leximemo.cli review abundant 3 --answer "大量的"
python -m leximemo.cli retire abundant    # 太简单：永久移出复习队列
python -m leximemo.cli retire abundant --restore
python -m leximemo.cli demo

# 方案 B：接 MiniMax
cp .env.example .env
# 编辑 .env 填入 MINIMAX_API_KEY
python -m leximemo.cli enrich abundant
python -m leximemo.cli review plentiful 2 --answer "充足的"

# 测试
python -m unittest discover -s tests -v
```

CLI 会读取当前目录的 `.env`（也可用系统环境变量），**不会把 Key 写进数据库或日志**。

### 本地网页版

```bash
python webui.py --host 127.0.0.1 --port 8765
# 浏览器打开 http://127.0.0.1:8765
```

网页版只监听本机，API Key 只在服务端读取、不会下发到浏览器。

- **词库选择**：顶部下拉框可在「全部词库 / 大学英语四级 CET-4 / 大学英语六级 CET-6 / 雅思 IELTS / 托福 TOEFL / 考研 / GRE」之间切换，切换后立即生效并记住选择。内置词库定义在 `banks/manifest.json`，首次启动自动导入；同一个单词可以同时属于多个词库。内置词库数据来自开源项目 [kajweb/dict](https://github.com/kajweb/dict)（有道/新东方的真题核心词与新东方词汇），共约 1.8 万词，转换脚本为 `tools/build_banks.py`，如需更新词库运行 `python tools/build_banks.py` 后删除数据库重新导入即可。
- **每天新词**：顶部可设置额度（默认 10，范围 0–500）。到期的复习词不受额度限制，当天已学新词达到额度后不再引入新词。
- **评分按钮**：中文主标签「忘了 / 吃力 / 记住 / 轻松」，鼠标悬停可看到各自对记忆状态的影响；「显示释义」默认隐藏，点一下才展开。
- **发音与例句**：喇叭图标调用 MiniMax `speech-2.8-turbo` 生成 MP3 并缓存，接口固定 `language_boost: "English"` 并使用英语音色，避免自动识别成西班牙语等其他语种；「LLM 例句/助记」生成例句、翻译、助记和易混词。
- **太简单 · 不再复习**：确认后把单词永久移出复习队列；被移除的词不再进入任何词库的待背列表，页面底部的「已永久移除」区域可以一键恢复。

### 评分等级

`review <word> <rating>` 中 rating 为 1–4：

| 值 | 含义 | 对记忆状态的影响 |
| --- | --- | --- |
| 1 | Again / 完全忘了 | S 大幅下降、D 上升、lapses +1 |
| 2 | Hard / 想起来了但很吃力 | S 小幅上升、D 微升 |
| 3 | Good / 正常回忆 | S 稳定增长 |
| 4 | Easy / 脱口而出 | S 快速增长、D 微降 |

传 `--answer` 时，rating 会先由 MiniMax 的评分结果校准，再进入调度器。

---

## 目录结构

```
leximemo/
├── README.md                  # 本文件：方案对比 + 快速开始
├── pyproject.toml
├── .env.example
├── docs/
│   ├── DESIGN.md              # 记忆模型公式、参数、数据模型、演进路线
│   └── API_MINIMAX.md         # MiniMax 接入细节与 curl 示例
├── banks/
│   ├── manifest.json          # 内置词库清单（id / 名称 / CSV 路径）
│   ├── cet4.csv / cet6.csv / ielts.csv / toefl.csv / kaoyan.csv / gre.csv
│   │                              # 由开源词库 kajweb/dict 转换而来
├── tools/
│   └── build_banks.py         # 从开源词库重建 6 个 CSV 的转换脚本
├── src/leximemo/
│   ├── models.py              # Word / MemoryState / ReviewLog
│   ├── scheduler.py           # 可配置遗忘曲线与调度逻辑
│   ├── storage.py             # SQLite 持久化 + 词库关系 + LLM/音频缓存
│   ├── banks.py               # 词库清单加载与首次导入
│   ├── prompts.py             # 提示词模板
│   ├── llm.py                 # MiniMax OpenAI 兼容客户端（标准库实现）
│   ├── tts.py                 # MiniMax 语音合成（T2A v2）
│   └── cli.py                 # 命令行入口与 demo
├── examples/words.csv
├── webui.py                   # 本地网页版入口
└── tests/
    ├── test_scheduler.py / test_storage.py / test_llm.py
    ├── test_tts.py / test_banks.py
```

核心逻辑只依赖 Python 标准库；`requests`/`openai` 都不是必需项，方便你直接读源码改算法。

---

## 为什么参数要开放

`src/leximemo/scheduler.py` 里的 `SchedulerConfig` 就是你的「记忆曲线控制台」：

```python
SchedulerConfig(
    target_retention=0.90,   # 目标保留率：越高复习越密
    decay="power",           # power=(1+t/S)^-p 或 exponential=exp(-p*t/S)
    decay_power=1.0,         # 遗忘曲线陡峭程度
    growth=1.6,              # 成功回忆后稳定性增长系数
    lapse_factor=0.35,       # 遗忘后稳定性保留比例
    interference_weight=0.8, # LLM 语义混淆对稳定性的惩罚权重
)
```

改一个数，跑 `python -m leximemo.cli demo`，就能看到复习间隔怎么变。这正是现有软件不给你做的事。

---

## 隐私与成本

- 学习状态、复习日志、用户答案默认**全部存在本地 SQLite**（`leximemo.db`）。
- 只有调用 LLM 时才把「当前单词 + 你的答案」发给 MiniMax；可以在 `llm.py` 里关闭上传用户答案，只让 LLM 生成例句。
- LLM 结果入缓存，同一个单词不会重复付费；`enrich --refresh` 才强制重新生成。
- 没有 API Key 时，所有 LLM 方法返回确定性的本地兜底内容，**功能不中断**。

---

## 路线图

- [x] DSR/FSRS 风格调度核心，参数全开放
- [x] MiniMax OpenAI 兼容客户端、JSON 输出、缓存、离线兜底
- [x] CLI 与可复现 demo
- [x] 本地 Web UI（标准库 http.server，仅监听 127.0.0.1）
- [x] 内置词库（CET4/CET6/雅思/托福/考研/GRE）与词库选择
- [x] 「太简单」永久移除与恢复
- [ ] 参数优化器：用自己的复习日志拟合 D/S 参数
- [ ] 多模型后端（Anthropic 兼容协议、本地 Ollama）
- [ ] 导入 Anki 牌组 / 导出复习统计

欢迎提 issue 和 PR；如果要改算法，请先改 `SchedulerConfig` 而不是硬编码系数。

## License

MIT
