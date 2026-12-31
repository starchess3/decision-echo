# 平行宇宙之镜 · DecisionEcho

没有谁真的能重来一次。但你可以，在决定之前，先听见两条路上未来的自己——会以什么方式后悔。

一个基于 DeepSeek 的「决策后悔预演」工具。它和普通 AI 问答的本质区别在于：**它不只回答一次，而是一台会持续校准的"后悔测量仪"**——先预演、再等时间应验、再根据真实结果修正自己对你这个人的判断。

## 核心闭环

```
决策 → 三段式预演 → 存入档案（带「回访时间」）
                          ↓ 到点回访
                你填：走了哪条路 + 每个维度的真实后悔分
                          ↓
               ┌─────────────────────────────┐
               │ ① 命中/偏差计分卡（预测 vs 实际）│
               │ ② AI 应验复盘（说中了什么/漏了什么）│
               │ ③ 更新「个人后悔画像」            │
               └─────────────────────────────┘
                          ↓ 画像反哺
              下一次预演时，AI 会带上一句：
              「你过去在财务上的后悔比预测重 +2 分，这次我把财务权重调高」
```

一句话定位：ChatGPT 回答「我该选哪个」，DecisionEcho 回答「**你这个人，通常会为什么后悔**」。

## 三段式流水线

```
① 解析      把一段纠结自述结构化为「选项 / 处境 / 约束 / 价值观 / 人格种子 / 检索词」
①.5 联网检索  调用 DeepSeek 搜索接口，拉取该决策涉及行业的最新真实信息
② 平行模拟  A、B 两条路径并行，各写 3 段「后悔独白」（1 年内 / 3-5 年 / 10 年）
③ 后悔称量  两条路的后悔风险雷达图 + 价值兑现度 + 倾向建议，外加「旁观者视角」
```

其中 ①.5 的联网检索会把当前行业情报注入 ②③，让预演锚定在当下的真实处境上（并标注来源、明确"非预言"）。

内嵌的推演原则来自后悔心理学的朴素规律：损失厌恶、机会成本、不可逆性、以及「长期里没做的事比做过的事更让人意难平」。

### 个人信息采集

用户可先在「👤 我的信息」里填一份个人档案（称呼 / 年龄段 / 身份 / 学历 / 专业 / 技能 / 工作经历 / 风险偏好 / 性格标签 / 长期价值观 / 处境）。解析阶段会**优先用这些真实信息锚定 `persona_seed`**，只对缺失部分做推断——让预演从第一次起就更贴合本人，而非每次从纠结文字里猜测。

## 一键体验（演示模式，无需 API key）

克隆仓库后，无需配置任何密钥即可看到完整效果：

```bash
python seed_demo.py                    # 灌入 4 条演示决策（真实 API 生成的完整结果）
uvicorn server:app --app-dir . --host 127.0.0.1 --port 8000
```

浏览器打开 http://127.0.0.1:8000：

- 📁 **决策档案**：4 条决策（3 条「已应验」+ 1 条「待应验」），点「查看」可看到完整的平行宇宙、雷达图、🌐 行业情报、🧬 画像校准、应验计分卡与 AI 复盘。
- 🧬 **后悔画像**：基于 3 次应验算出的个人后悔指纹（后悔倾向、最常后悔的维度、预测偏差、行动/不行动后悔分布）。
- 👤 **我的信息**：已填好的示例个人档案（学历/技能/工作经历等）。

> 演示数据 `demo_seed.json` 是用真实 DeepSeek API 生成的完整结果；只有「新生成一条决策」才需要配置 API key（见下文「快速开始」）。

## 快速开始

### 1. 准备

- Python 3.10+
- DeepSeek API Key（在 [platform.deepseek.com](https://platform.deepseek.com) 获取）

```bash
pip install -r requirements.txt
```

### 2. 配置密钥

把 key 写进环境变量（本项目不读 `.env`，直接从环境变量取）：

```bash
export DEEPSEEK_API_KEY=sk-xxxx   # 或写入 ~/.zshrc 后 source ~/.zshrc
# 可选：
export DEEPSEEK_MODEL=deepseek-chat          # 默认 deepseek-chat
export DEEPSEEK_BASE_URL=https://api.deepseek.com   # 默认官方地址
export DEEPSEEK_SEARCH=1                     # 联网检索开关，设 0 关闭（检索按次计费，约 5 元/千次）
```

### 3. 启动

```bash
uvicorn server:app --app-dir /Users/zhouxingli/decision_echo --host 127.0.0.1 --port 8000
```

浏览器打开 http://127.0.0.1:8000

## 项目结构

```
decision_echo/
├── server.py          # FastAPI 服务：路由 + 并行编排 + 持久化接口
├── ai.py              # DeepSeek 客户端 + 三段式流水线 + 追问 + 应验复盘
├── profile.py         # 后悔指纹：计分卡 / 画像 / 个性化校准（纯算法，不调 LLM）
├── db.py              # SQLite 持久化层（决策档案 + 应验记录）
├── static/
│   └── index.html     # 单文件前端（深色科幻风，含雷达图/动画/档案/回访/画像）
├── seed_demo.py       # 一键灌入演示数据（无需 API key）
├── demo_seed.json     # 预生成的演示数据（4 条完整决策）
├── data/              # 运行时生成的 SQLite 数据库（已 gitignore）
└── requirements.txt   # fastapi / uvicorn / requests
```

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/health` | 健康检查 |
| `POST` | `/echo` | 主流程：`{text, values, revisit_days}` → 预演 + 落库，返回带 `id` 的结果 |
| `POST` | `/echo/stream` | 流式主流程：SSE 分阶段推送（parsed → monologue_a/b → analysis/observer → done），前端逐段渲染 |
| `POST` | `/followup` | 多轮追问：`{context, question}` |
| `GET` | `/archive` | 档案列表 |
| `GET` | `/archive/{id}` | 单条档案（含完整预演结果 + 应验记录） |
| `DELETE` | `/archive/{id}` | 删除档案 |
| `POST` | `/archive/{id}/revisit` | 回访：`{chosen_path, overall_regret, regret_scores, would_switch, regret_lean, reflection}` → 计分卡 + AI 复盘 + 更新画像（regret_lean 区分「为做过/没做的事后悔」） |
| `GET` | `/profile` | 个人后悔画像 |
| `GET` | `/me` | 用户个人信息（学历/技能/工作经历等） |
| `POST` | `/me` | 保存个人信息 |
| `DELETE` | `/me` | 清空个人信息 |

## 后悔画像怎么算

画像完全由确定性算法计算（不依赖 LLM），保证可复现、可解释：

- **计分卡**：对每条已应验决策，逐维度算「预测后悔风险 − 实际后悔」的偏差，得到 MAE（平均绝对误差）、命中率（是否识别出你最痛的维度）。
- **画像**：跨多次决策聚合，得到你最常后悔的维度、哪些维度被系统性高估/低估、以及「更常为做过的事后悔 / 更常为没走的路后悔」的倾向。
- **反哺**：画像转成一段文字，注入下一次 `/echo` 的「后悔称量」prompt，形成闭环校准。

## 说明

- 这不是预言，而是基于处境与选择结构做的反事实推演。结果仅供自我审视，不构成任何建议。
- 档案与应验记录存在服务端 SQLite（`data/decision_echo.db`），跨设备持久、不会随浏览器清缓存而丢失。
