# AGENTS.md — arxiv2md-beta AI 协作入口

> 面向 AI agent（Claude Code 等）的可机械执行子集。规则与不变式以 `CONVENTIONS.md` 为准；
> 架构深度解析见 `docs/architecture.md`，逐文件模块地图见 `README.md` §项目结构，用户用法见 `README.md`。

## 目录指针

| 路径 | 作用 |
|---|---|
| `src/arxiv2md_beta/cli/` | 入口层（Typer；参数解析 + 编排调用，业务在 `runner/`） |
| `ingestion/` / `web/` | 论文编排层 / Web 文章旁路（微信、知乎、通用博客） |
| `network/` → `sources/` → `ir/` → `output/` | 取源 → 源适配 → IR 三层 → 落盘（单向无环） |
| `ir/builders/` · `transforms/` · `emitters/` | 前端桥 / 中端 Pass / 后端发射；唯一管线工厂在 `transforms/pipeline.py` |
| `config/` + `utils/` | 配置（YAML + loader + schema）与横切基础层 |
| `tests/test_golden_snapshot.py` | builder→pipeline→emitter 全链路黄金快照 |
| `docs/architecture.md` / `docs/OPERATIONS.md` | 架构设计 / 用户级安装与升级排障 |
| `CHANGELOG.md` | 用户可见变更与破坏性变更 |

## 硬性规则

1. 包间依赖沿数据流单向无环：`cli → ingestion/web → {network → sources → ir → output}`；新增包间依赖前先对照本文指针（详见 `CONVENTIONS.md` §二）。
2. 新功能优先在 `ir/` 实现（新 Pass / Emitter / Builder 内抽取）；`ir/builders` 是唯一允许接触格式细节的 ir 成员（§二）。
3. `build_default_pipeline` 是唯一管线工厂，顺序敏感；不许手搓 `PassPipeline`（§二）。
4. 所有网络请求走 `httpx.AsyncClient`，重试用 `network/retry.py` 原语；「确认 404」与「重试耗尽」用哨兵区分（§二）。
5. 后处理单次单层：`finalize_markdown` 在 emission 层应用一次，CLI 层不重复（§二）。
6. Pass 就地变异 `DocumentIR` 且非纯函数，每文档只跑一次；需保留原貌先 `deepcopy`（§二）。
7. src 内禁裸 `raise ValueError/RuntimeError`，用 `exceptions.py` 类型化异常；未知 IR 节点类型必须 raise，不静默丢弃（§四）。
8. 版本号只在 `pyproject.toml` 改；新增可选依赖后用户级 `uv tool` 环境不会自动获得，须按 `docs/OPERATIONS.md` 重装（§三）。
9. 提交前本地 hook 运行密钥扫描 + `pre-commit run`；hooksPath 不随仓库分发，新 clone 后手动 `git config core.hooksPath .githooks`（§四）。

## 验证命令

```bash
uv sync                                   # 基础安装（dev group 默认随同步安装）
uv sync --extra latex                     # LaTeX 模式（需系统 Pandoc）
uv sync --extra browser                   # 知乎 Playwright 渲染
uv run pytest tests/ -q                   # 全量（基线 1044 passed / 3 skipped）
uv run pytest tests/test_query_parser.py -v
GOLDEN_REGEN=1 uv run pytest tests/test_golden_snapshot.py   # 有意变更输出时重生成快照
ruff check src/arxiv2md_beta tests && ruff format --check src/arxiv2md_beta tests
mypy src/arxiv2md_beta
```

黄金快照 regen 后须人工确认 diff 再提交；集成测试注意 `use_cache` 会命中真实缓存绕过 `respx` mock（详见 `CONVENTIONS.md` §三）。
