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

## 后端（W2 已可用）

```powershell
# 建库，并把 testPPT 下的课件全部入库（6 张表：5 业务表 + 1 张 FTS5 虚表）
python scripts/init_db.py --index testPPT --reset

# 起服务（默认 http://127.0.0.1:8000）
python src/backend/app.py
```

另开一个终端，两个接口各试一次：

```powershell
# 上传课件（会解析、切块、入 FTS5）
curl.exe -X POST http://127.0.0.1:8000/upload -F "file=@testPPT/第3章.pptx"

# 提问（返回答案 + 引用页码 + 会话轮次）
curl.exe -X POST http://127.0.0.1:8000/tutor -H "Content-Type: application/json" -d "{\"question\":\"数组越界会怎样\"}"
```

- 返回结构见 [docs/字段清单.md](docs/字段清单.md)，七步调用链见 [docs/调用链.md](docs/调用链.md)。
- 没配 `LLM_API_KEY` 时 `/tutor` 走抽取式兜底（直接回最相关一段原文），照样能跑通全流程。
- 默认排序用自写 BM25，可用 `{"scorer":"fts5"}` 切回基线，用于对比。

## 协作约定

- 不直接推 `main`：每个人建自己的分支（如 `feat/retrieval-fts5`），推上去开 PR，由另一人 review 后再合并。
- `.env`、`*.db`、`.venv` 已在 `.gitignore` 里，不要提交。
- 提交信息统一前缀：`feat:` 新功能 / `fix:` 修 bug / `docs:` 文档 / `chore:` 杂项。
