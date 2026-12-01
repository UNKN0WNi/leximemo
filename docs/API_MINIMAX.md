# MiniMax API 接入说明

本项目使用 **OpenAI 兼容协议**（`POST {base_url}/chat/completions`），这样核心客户端只依赖 Python 标准库 `urllib`，不需要安装 `openai` 或 `anthropic` SDK。

## 1. 区域、地址与模型

MiniMax 国内站与国际站的 Key 和地址不通用，**Key 来自哪个站就用哪个站的 base_url**。

| 站点 | OpenAI 兼容 base_url | Anthropic 兼容 base_url |
| --- | --- | --- |
| 国内 | `https://api.minimax.cn/v1` | `https://api.minimax.cn/anthropic` |
| 国际 | `https://api.minimax.io/v1` | `https://api.minimax.io/anthropic` |

当前主推文本模型（以控制台实际可选为准）：

- `MiniMax-M3.1-Flash`：1M 上下文，思考深度可调，性价比高，**本项目默认值**
- `MiniMax-M3`：1M 上下文，多模态/编码旗舰
- 官方同时推荐 Anthropic 兼容协议（支持 thinking block 与 prompt cache）；本项目为保持零依赖选 OpenAI 兼容协议。如果你之后要接思考过程，把 `MINIMAX_BASE_URL` 改成 `.../anthropic` 并换用官方 SDK 即可。

> 注意：早期 `MiniMax-M2.7` / `M2.5` / `M2.1` / `M2` 等按量付费模型已按官方公告在 2026-11-18 下线；旧教程里的模型名请不要照抄，始终从控制台复制当前模型 ID。

鉴权：所有请求带 Header `Authorization: Bearer <MINIMAX_API_KEY>`。Key 分「按量付费 API Key」和「订阅 Key（M Plan）」两种，权限不同，别混用。

---

## 2. 最小请求示例

```bash
curl https://api.minimax.cn/v1/chat/completions \
  -H "Authorization: Bearer $MINIMAX_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "MiniMax-M3.1-Flash",
    "messages": [
      {"role": "system", "content": "你是英语词汇学习助手。只输出 JSON。"},
      {"role": "user", "content": "为单词 abundant 生成一条英文例句。"}
    ],
    "response_format": {"type": "json_object"},
    "max_tokens": 2048
  }'
```

响应中的 `choices[0].message.content` 是 JSON 字符串；`src/leximemo/llm.py` 会做解析、去代码块包裹和失败降级。

有思考能力的模型会先输出推理内容，占用 token 预算。因此：

- `max_tokens` 不要设得太小（本项目默认 2048），否则可能在思考未结束时被截断，拿不到正文；
- 不需要思考时可用 `reasoning_effort: "low"`（若该模型支持）降低开销；
- 官方可能忽略 `temperature`，不要把它当成必生效的开关。

---

## 3. 本项目用到的环境变量

见 `.env.example`：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MINIMAX_API_KEY` | 空 | 必填；为空时所有 LLM 方法走本地兜底 |
| `MINIMAX_BASE_URL` | `https://api.minimax.cn/v1` | 国际站改成 `https://api.minimax.io/v1` |
| `MINIMAX_MODEL` | `MiniMax-M3.1-Flash` | 从控制台复制模型 ID |
| `MINIMAX_MAX_TOKENS` | `2048` | 单次输出上限 |
| `MINIMAX_TIMEOUT` | `30` | 请求超时秒数 |
| `MINIMAX_REASONING_EFFORT` | 空 | 可选，如 `low` / `high` |

CLI 启动时从当前目录 `.env` 读取；也可以在 shell 里直接 export。**不要把 `.env` 提交到 git**（`.gitignore` 已包含）。

---

## 4. 两个业务接口

### 4.1 `enrich`：生成学习内容

系统提示词要求只输出 JSON：

```json
{
  "sentence": "The region has an abundant supply of fresh water.",
  "translation": "该地区有充足的淡水供应。",
  "mnemonic": "ab-（加强）+ und（波浪）→ 波浪一样多 → 丰富的",
  "collocations": ["abundant supply", "abundant resources"],
  "confusable": ["plentiful", "ample", "abundant"]
}
```

结果写入 `words.note`，并缓存到 `llm_cache`；同一单词不会重复调用，除非 `enrich --refresh`。

### 4.2 `grade_answer`：细粒度判分

```json
{
  "correctness": 0.82,
  "confusion": 0.45,
  "hint": "你想到的 plentiful 语义接近，但 abundant 更强调量多且自然充裕。"
}
```

`correctness` 用于校准用户自评 rating，`confusion` 作为语义干扰因子进入调度器公式（见 `docs/DESIGN.md` 第 3 节）。

### 4.3 `tts`：听发音

语音合成走独立的 T2A 端点，不是 `chat/completions`：

```
POST {base_url}/t2a_v2
```

关键字段：`model: "speech-2.8-turbo"`（或 `speech-2.8-hd`）、`text`、`language_boost: "English"`（**强制按英语发音**；`auto` 会让模型自行猜语种，某些词可能被读成西班牙语/法语腔）、`output_format: "hex"`、`voice_setting.voice_id: "English_captivating_female1"`（英语音色，默认；可在 `.env` 改）、`audio_setting.format: "mp3"`。响应的 `data.audio` 是 hex 编码的 MP3，客户端解码后存入 `audio_cache` 表，同一个词只生成一次。

> 坑：国内站 `language_boost` 只接受英文枚举值（如 `English` / `en`），传中文 `英语` 会报 `2013 invalid params`。本项目已固定为 `English`，并把缓存 key 升到 `v2` 以作废旧音频。

环境变量：`MINIMAX_TTS_MODEL`、`MINIMAX_TTS_VOICE`。网页端对应 `GET /api/audio?term=...`，返回 `audio/mpeg`；若接口失败，前端回退到浏览器自带的 `speechSynthesis`。

---

## 5. 成本控制与健壮性

1. **缓存优先**：所有生成类调用先查 `llm_cache`；判分类调用因为依赖用户答案默认不缓存。
2. **短输出**：提示词明确「只输出 JSON，不要解释」，并限制数组长度。
3. **超时与重试**：默认 30 秒超时，最多 2 次尝试，第二次仍失败则降级。
4. **离线兜底**：无 Key 或网络失败时，`enrich` 返回基于释义的模板内容，`grade_answer` 返回 `correctness=0.7, confusion=0.0`，保证 `review` 流程不中断。
5. **日志脱敏**：日志只打印状态码和错误类型，不打印 Header 或 Key。

---

## 6. 常见问题

**Q：返回 401 / 403？** 检查 Key 是否复制完整、是否属于当前站点、是否开通了对应模型权限。

**Q：返回 404 model not found？** 模型 ID 写错或已下线，去控制台复制当前模型名。

**Q：返回内容里带 ```json 代码块？** 客户端已做剥离；若自定义提示词仍出问题，可把 `response_format` 保留为 `json_object`。

**Q：能用国际站吗？** 可以，把 `MINIMAX_BASE_URL` 设为 `https://api.minimax.io/v1`，并使用国际站 Key。价格与国内站分开计算。

**Q：想用 Anthropic 协议？** 官方推荐该协议，可用 `anthropic` SDK 设 `base_url=https://api.minimax.cn/anthropic`；届时只需替换 `src/leximemo/llm.py` 的请求层，调度器和存储层不用动——这正是解耦的好处。
