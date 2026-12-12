# AI 学习助手（追问式）

不只直接给答案，而是先反问、等你作答、诊断你的错因，再给结论和出处。

## 仓库结构

```text
src/
  retrieval/      # A：检索与追问（FTS5、BM25、追问阶梯）
               fts5_demo.py   ← 现在就能跑的检索 demo
  backend/        # B：后端与数据（SQLite 建表、接口、调用链）
  frontend/       # C：前端（问答页、轮次提示、引用跳页）
  eval/           # D：评测（题库、脚本、试用记录）
docs/             # 题库、对照表、失败案例（题库也可以放飞书，二选一）
data/index/       # 本地 SQLite，不进仓库
```

## 快速开始（每个人都要做一次）

```powershell
# 1. 克隆（把 <repo-url> 换成组里的仓库地址）
git clone <repo-url>
cd my-first-repo

# 2. 建虚拟环境并激活
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. 装依赖（用清华镜像）
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 4. 配 Key（第一次才需要）
Copy-Item .env.example .env

# 5. 验证检索通路
python src/retrieval/fts5_demo.py
```

第 5 步应打印 `FTS5 可用: True`，并对三个查询各返回 3 条带页码的结果。

## 后端 + 前端（W2 已可用）

```powershell
# 建库，并把 testPPT 下的课件全部入库（6 张表：5 业务表 + 1 张 FTS5 虚表）
python scripts/init_db.py --index testPPT --reset
```

终端 1 起后端（默认 http://127.0.0.1:8000）：

```powershell
python src/backend/app.py
```

终端 2 起前端（仓库根目录执行，访问 http://localhost:8080/src/frontend/index.html）：

```powershell
python -m http.server 8080
```

`/upload` 支持三种格式：

| 格式 | 说明 | 引用展示 |
|---|---|---|
| `.pptx` | 课件，一页一块 | 第X章第N页 |
| `.pdf` | 课件，一页一块（仅文本层，扫描件不支持） | 第X章第N页 |
| `.json` | 语音笔记转写（见 docs/协作说明-语音笔记.md） | 第X讲 mm:ss |

同名课程重复上传会覆盖旧索引，响应里的 `replaced` 会列出被替换的文件名。

命令行单独试两个接口：

```powershell
# 上传课件（pptx / pdf / json 均可）
curl.exe -X POST http://127.0.0.1:8000/upload -F "file=@testPPT/第3章.pptx"

# 提问（返回答案 + 引用 + 会话轮次）
curl.exe -X POST http://127.0.0.1:8000/tutor -H "Content-Type: application/json" -d "{\"question\":\"数组越界会怎样\"}"
```

## 追问模式（W3）

`/tutor` 默认还是「一问一答」；传 `"mode":"socratic"` 走先反问再作答的流程：

```powershell
# 第 1 轮：系统先反问（返回 action=ask、level=L1、session_id）
curl.exe -X POST http://127.0.0.1:8000/tutor -H "Content-Type: application/json" -d "{\"mode\":\"socratic\",\"question\":\"两个整数相除为什么结果丢了小数\"}"

# 第 2 轮：带上作答（命中则给结论，否则继续追问，3 轮封顶）
curl.exe -X POST http://127.0.0.1:8000/tutor -H "Content-Type: application/json" -d "{\"mode\":\"socratic\",\"session_id\":\"上一步返回的id\",\"user_answer\":\"两个整数相除结果还是整数，小数被截掉了\"}"
```

- 诊断四类：命中 / 部分 / 偏离 / 未答；答对不提前结束，L1→L2→L3 逐层深入
- 3 轮封顶，第 3 轮无论答得怎样都给结论 + 出处；中途 `"action":"give_up"` 放弃也会给结论
- 收尾答案会带上原始问题与追问记录重新检索 5 页，输出「直接回答 / 依据 / 例子 / 你卡在哪 / 小结」，不再罗列原文
- 课件范围外的问题会被判低置信：不硬答，列出候选页（`source=low_confidence`）
- 多轮协议和返回字段见 [docs/字段清单.md](docs/字段清单.md) 第六节，时序见 [docs/调用链.md](docs/调用链.md)

自测：

```powershell
python -m unittest discover -s tests -v    # 诊断 / 追问 / 拒答 / 多轮接口，18 条用例
```

## 评测（30 题基线）

```powershell
# 四个 scorer 的逐题对比（FTS5 / 改进版 / 自写 BM25 / BM25+同义）
python scripts/compare_scorers.py      # 输出 docs/BM25对比表.csv 里的数字
```

语料是 `testPPT/` 下五份课件，264 块（含 PPT 备注）。30 题口径下：基线 FTS5 严格/宽松/top3 = 15/21/28，自写 BM25 = 17/23/29，BM25+同义 = 17/23/28（数据见 `docs/BM25对比表.csv` 汇总行）。

- 复现步骤、口径定义、已知限制统一见 [docs/复现清单.md](docs/复现清单.md)。
- 产品侧四指标（先答率 / 平均轮次 / 放弃率 / 引用正确率）跑 `python scripts/eval_metrics.py`，读的是线上真实落库。

- 返回结构见 [docs/字段清单.md](docs/字段清单.md)，七步调用链见 [docs/调用链.md](docs/调用链.md)。
- 没配 `LLM_API_KEY` 时 `/tutor` 走抽取式兜底（直接回最相关一段原文），照样能跑通全流程。
- 配了模型后，最终答案走 `build_final_answer`（250–450 字，带追问记录）；qwen3 这类思考模型需
  `LLM_DISABLE_THINKING=1`（默认已开），否则 tokens 全花在 `reasoning_content` 上、正文为空。
- 默认排序用自写 BM25，可用 `{"scorer":"fts5"}` 切回基线，用于对比。

## 部署与复现（W4）

从一台干净的机器到可演示，按顺序执行：

```powershell
# 1. 环境
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 2. 配置（没有 Key 也能跑，答案走抽取式兜底）
Copy-Item .env.example .env
#   按需填：LLM_API_KEY / LLM_API_BASE / LLM_MODEL / EXTERNAL_API_TOKEN

# 3. 清库 + 预置 5 份课件（264 块）
python scripts/init_db.py --reset --index testPPT

# 4. 自测（31 条）
python -m unittest discover -s tests

# 5. 起服务
python src/backend/app.py            # 终端 1，8000
python -m http.server 8080           # 终端 2，静态页
```

演示前检查 `http://127.0.0.1:8000/health` 三项：`schema=v1.2`、`counts.chunks=264`、`llm_ready`（无 Key 为 false 属正常）。也可以直接跑自检：

```powershell
python scripts/check_setup.py
```

它会逐项检查 `.env`、LLM、语音 JSON 兼容性、数据库块数、端口占用，并给出修复命令。

离线演示：不配 Key 时所有答案走「课件原文兜底」，流程完整、引用正常，只是答案不是模型改写的；报告里要注明这一点。

外部协作接口（语音笔记组）默认只允许本机调用；要跨机器访问时在 `.env` 设 `EXTERNAL_API_TOKEN`，对方请求带 `X-API-Token` 头。

干净的机器常见问题：

| 现象 | 原因 / 处理 |
|---|---|
| `Address already in use` | 端口被占，`Get-NetTCPConnection -LocalPort 8000` 查 PID 后 `Stop-Process` |
| `LLM 已配置：False` | `.env` 不在仓库根目录，或 Key 还是占位文字 |
| 答案来源「课件原文兜底」 | 模型调用失败，看后端终端 `[llm] 调用失败（…401/404）` |
| `sqlite3.OperationalError: database is locked` | 两个后端同时写库，关掉多余进程；代码已设 5 秒 busy_timeout |

## 协作约定

- 不直接推 `main`：每个人建自己的分支（如 `feat/retrieval-fts5`），推上去开 PR，由另一人 review 后再合并。
- `.env`、`*.db`、`.venv` 已在 `.gitignore` 里，不要提交。
- 提交信息统一前缀：`feat:` 新功能 / `fix:` 修 bug / `docs:` 文档 / `chore:` 杂项。
