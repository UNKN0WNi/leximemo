# 记忆模型设计

## 1. 问题定义

常见背单词软件的记忆曲线通常是「固定阶梯」：1/2/4/7/15/30 天。它有三个硬伤：

- **不可调**：同一个间隔对所有人一视同仁，但用户的遗忘速度差异很大；
- **只看二值结果**：答对/答错无法表达「想起来了但和近义词搞混」；
- **无语义信息**：`affect` / `effect` 这类词即使按曲线复习对了，也仍可能用错。

本项目的设计原则：

1. 排期算法与内容生成解耦，排期永远本地可运行；
2. 记忆状态用连续变量表达，所有系数外置为配置；
3. LLM 只提供两类信号：**语义混淆度**和**作答正确度**，不直接决定复习时间；
4. 任何 LLM 调用失败都不影响核心流程。

---

## 2. DSR 记忆状态

每个单词维护四个核心变量（FSRS 的 DSR 模型）：

| 变量 | 符号 | 范围 | 含义 |
| --- | --- | --- | --- |
| 难度 | D | 1–10 | 越大越难记住，初始 5 |
| 稳定性 | S | >0 天 | 记忆强度，近似「90% 能记住的天数」 |
| 可提取性 | R | 0–1 | 当前时刻能回忆出的概率 |
| 复习次数 | reps / lapses | 整数 | 成功 / 遗忘次数 |

### 2.1 遗忘曲线（两种可切换）

默认把 **S 定义为保留率降到 90% 所需的天数**，因此 `R(S)=0.9` 对两种曲线都成立。

**幂律（power，默认）**

```
R(t) = (1 + t / (9 * S)) ^ (-p)
```

`p=1` 时：`R(S) = (1 + 1/9)^-1 = 0.9`。`p` 越大曲线越陡。

**指数（exponential）**

```
R(t) = 0.9 ^ (t / S)
```

`R(S)=0.9` 天然成立，形式更简单，长期尾部衰减比幂律更快。

### 2.2 下次复习间隔

给定目标保留率 `R*`（`target_retention`，默认 0.90）：

```
power:        Δt = 9 * S * ( R*^(-1/p) - 1 )
exponential:  Δt = S * ln(R*) / ln(0.9)
```

`R*` 调高 → 间隔变短、复习更密；调低 → 更省时间但遗忘风险上升。这是用户最该动手调的参数。

### 2.3 复习后的状态更新

设复习前预测可提取性为 `R`，评分 `g ∈ {1,2,3,4}`（Again/Hard/Good/Easy），LLM 给出的语义混淆度 `c ∈ [0,1]`（无 LLM 时为 0）。

**成功回忆（g ≥ 2）**

```
grade_mult = {2: 0.4, 3: 1.0, 4: 1.8}
S' = S * ( 1 + growth * grade_mult[g] * (1 - R) * (11 - D)/10 * (1 - c) )
```

含义：越接近遗忘边缘时成功回忆，稳定性增长越大（desirable difficulty）；词越难、语义越容易混淆，增长越少。

**遗忘（g = 1）**

```
S' = max(min_stability, S * lapse_factor * (1 - 0.5 * c))
lapses += 1
```

**难度更新**

```
d_step = {1: +1.0, 2: +0.3, 3: 0.0, 4: -0.3}
D' = clamp(D + d_step[g] + interference_weight * c, 1, 10)
```

**首次学习**（首次就与近义词混淆，起点也会更低）

```
S0 = {1: 0.4, 2: 1.0, 3: 2.5, 4: 6.0} 天 × (1 - 0.5 * c)
D0 = clamp(5 - 0.5 * (g - 3) + interference_weight * c, 1, 10)
```

---

## 3. LLM 信号如何进入调度器

`llm.grade_answer()` 返回：

```json
{
  "correctness": 0.82,
  "confusion": 0.45,
  "hint": "plentiful 多指数量充足，abundant 更强调富集；此处语境用 plentiful 更自然。"
}
```

- `correctness`：LLM 对用户中文回忆的判断（0–1）。CLI 传 `--answer` 时用它把用户自评 rating 校准一档：≥0.9→4，≥0.7→3，≥0.4→2，否则→1。
- `confusion`：用户答案与目标词/近义词的混淆程度，作为上面公式里的 `c`，直接压低 `S'` 并抬高 `D'`。

这一步是本项目相对普通 SRS 的关键差异：**同一个「答对」，如果是靠近义词蒙对的，下次来得更早。**

`llm.enrich()` 生成例句、翻译、助记、常见搭配、易混词，写入 `words.note` 与 `words.tags`，并在本地缓存，避免重复付费。

---

## 4. 数据模型（SQLite）

```sql
CREATE TABLE words (
  id TEXT PRIMARY KEY,
  term TEXT UNIQUE NOT NULL,
  meaning TEXT NOT NULL,
  phonetic TEXT,
  tags TEXT,          -- JSON array
  note TEXT,          -- LLM 生成的例句/助记（JSON）
  created_at TEXT
);

CREATE TABLE memory_states (
  word_id TEXT PRIMARY KEY,
  difficulty REAL DEFAULT 5.0,
  stability REAL DEFAULT 0.0,
  reps INTEGER DEFAULT 0,
  lapses INTEGER DEFAULT 0,
  last_review TEXT,
  due TEXT,
  state TEXT DEFAULT 'new',
  retired INTEGER DEFAULT 0   -- 1 = 太简单，永久移出复习队列
);

CREATE TABLE banks (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  builtin INTEGER DEFAULT 0
);

CREATE TABLE word_banks (     -- 多对多：一个词可同时属于多个词库
  word_id TEXT NOT NULL,
  bank_id TEXT NOT NULL,
  PRIMARY KEY (word_id, bank_id)
);

CREATE TABLE review_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  word_id TEXT NOT NULL,
  reviewed_at TEXT NOT NULL,
  rating INTEGER,
  correctness REAL,
  confusion REAL,
  interval_before REAL,
  interval_after REAL,
  source TEXT          -- 'user' | 'llm'
);

CREATE TABLE llm_cache (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  created_at TEXT
);
```

所有时间存 UTC ISO 字符串；`due` 为到期时间。

---

## 5. 三种方案的工程取舍

| 维度 | A 纯本地曲线 | B FSRS + LLM 干扰因子 | C LLM 导师主导 |
| --- | --- | --- | --- |
| 离线可用 | 完全 | 排期可用，内容降级 | 否 |
| 每次复习成本 | 0 | 仅首次生成 + 可选判分 | 每次都调用 |
| 个性化维度 | 用户自评 | 自评 + 语义混淆 | 语境化出题 + 解释 |
| 实现复杂度 | 低 | 中（当前默认） | 高 |
| 主要风险 | 语义盲区 | Key/网络依赖，需缓存 | 成本、延迟、幻觉 |

方案 C 可以在 B 的基础上把 `enrich` 换成「每次复习动态出题」，并把 `grade_answer` 的 prompt 扩展为多轮 Socratic 追问，调度器保持不变。

---

## 6. 如何评价与调参

1. **校准误差**：对每条复习日志，记录复习前的预测 `R` 和实际是否答对，统计 `|R - actual|` 的均值；理想值应随经验下降。
2. **工作量 vs 保留率**：固定 `target_retention`，比较 A/B 方案在 30 天内的复习次数和抽检正确率。
3. **参数拟合（后续）**：收集足够日志后，用 `fsrs-optimizer` 或自己写网格搜索，最小化预测误差，把结果写回 `SchedulerConfig`。
4. **A/B  yourself**：同一批词分成两组，一组开 LLM 干扰因子，一组关掉，跑两周看错用率。

---

## 7. 演进路线

- v0.1：调度核心 + SQLite + CLI（当前）
- v0.2：本地 Web UI / Tauri 壳，可视化曲线
- v0.3：参数优化器，从复习日志拟合 D/S
- v0.4：Anki 导入导出、多后端 LLM、批量离线生成

设计取舍欢迎讨论：如果你认为指数衰减比幂律更贴合你的遗忘方式，直接改 `SchedulerConfig.decay` 并在 issue 里说明你的数据。
