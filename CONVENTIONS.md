# CONVENTIONS.md — arxiv2md-beta 唯一权威规范

> 受众：本仓库开发者与 AI 协作 agent。与 `README.md` / `AGENTS.md` 冲突时以本文为准。
> 只写规则与不变式，不写教程；命令见 `AGENTS.md`，参数细节以 `arxiv2md-beta <cmd> --help` 为准，
> 架构设计原因见 `docs/architecture.md`。

## 一、范围

- **进本仓库**：arXiv 论文 → Markdown 的转换器（HTML / LaTeX / Web 文章）、IR 中间表示、结构化导出及配套 CLI。
- **不进**：论文原文与抓取缓存产物、生成的输出目录、`paper.yml` 之外的真实数据。
- 逐文件模块地图在 `README.md` §项目结构；本文不复述文件清单，只写约束。

## 二、命名与结构

### 2.1 技术栈

- Python ≥ 3.10；构建用 uv + uv_build（PEP 517），版本单源在 `pyproject.toml` 的 `version`，运行时经 `importlib.metadata` 解析。
- 核心依赖：`beautifulsoup4`（HTML）、`httpx`（异步 HTTP）、`pydantic`（IR 与配置）、`typer`（CLI）、`rich`（进度/表格）、`loguru`（按次日志）、`tiktoken`、`Pillow` / `pdf2image`、`aiofiles`、`trafilatura` / `markdownify`。
- 可选：`pypandoc` + 系统 Pandoc（LaTeX 模式）、`TexSoup`（TeX 分析）、`playwright`（知乎 JS 挑战站点，`browser` extra）。

### 2.2 分层与依赖方向

- 数据流：`cli → ingestion/web → {network → sources → ir → output}`；`config/` 与 `utils/` 为横切基础层。包间依赖**无环**。
- `cli/` 只做参数解析与编排调用，业务在 `runner/`；`ingestion/` 统一四路论文输入为 `(params, query, sections, dir)` 签名；`web/` 是独立于论文 IR 管线的抽取旁路。
- 输入语义（查询模型 + 解析）在 `ingestion/query.py`，输出契约在 `ingestion/results.py`，跨层契约在 `contracts.py`，IR 在 `ir/`；`params.py` 由 CLI 与 ingestion 共享，避免 `ingestion → cli` 依赖倒置。
- 新取源逻辑进 `sources/`，新输出格式进 `ir/emitters/` + `output/`，Web 抽取进 `web/`，新功能优先在 `ir/`。`ir/builders/` 是唯一允许接触格式细节的 ir 成员（前端桥，按设计依赖 `sources`）。

### 2.3 管线与关键单一来源

- **唯一管线工厂**：`ir/transforms/pipeline.py::build_default_pipeline(parser=…)`，顺序敏感，实际为 `[latex: SectionNumbering] → [SectionFilter?] → [remove_refs 过滤] → Numbering（编号 + 锚点 + 链接重定向，单一来源）→ FigureReorder`。没有独立 `AnchorPass`（已并入 `NumberingPass`）。
- 四条论文路径共享构建（`ingestion/build/builders.py`）与收尾（`ingestion/finalize/`），落盘统一 `finalize/persist.py`。
- 统一重试在 `network/retry.py`；「确认 404」与「重试耗尽」用哨兵区分，Crossref 负缓存只吃前者；缓存基于 mtime TTL（`network/download.py::is_cache_fresh`）。
- 后处理单次单层：`output/markdown/postprocess.py::finalize_markdown` 在 emission 层应用一次，CLI 层不重复。
- Pass 就地变异 `DocumentIR` 且非纯函数，每文档只跑一次；需保留原貌时先 `deepcopy`。未知 IR 节点类型必须 raise（`EmitterError`），不静默丢弃。
- **IR 子节点单一来源**：遍历/收集一律走 `ir/visitor.py`（`walk` / `iter_block_descendants` / `iter_inline_lists` / `_CHILD_SPECS`），禁止再手写仅覆盖 `doc.sections` 的递归。新增或修改 IR 模型的可递归字段，必须在同一提交内同步 `_CHILD_SPECS`；`tests/ir/test_visitor.py` 会按 pydantic 字段反射对账，漏登记即失败。
- **命名方案显式传递**：`create_paper_output_dir(..., naming_scheme=...)` 由调用方传入，目录名与文件名共用同一值；禁止在目录层与文件层各自回退 settings 默认值。
- **包间依赖可执行守卫**：新增包间 import 后必须通过 `tests/test_architecture_deps.py`（无环、低层不倒置依赖高层）；依赖图与 `docs/architecture.md` 同步。
- 配置合并优先级：**命令行 > 环境变量（`ARXIV2MD_BETA_` 前缀、`__` 嵌套）> 用户 YAML（`--config` / `ARXIV2MD_BETA_CONFIG_PATH`）> 环境 profile > 默认 YAML**。旧版扁平环境变量名已不支持。

## 三、流程

### 3.1 构建与安装

`uv sync` 基础安装（dev group 默认随同步安装）；`--extra latex` 支持 LaTeX 解析（需系统 Pandoc）；`--extra browser` 支持知乎浏览器渲染（Playwright）。系统依赖：`poppler-utils`（PDF 转 PNG）、`pandoc`（LaTeX 模式）。用户级 `uv tool install` 不支持 `--extra`，必须用完整 `--with` 清单；改依赖后用户级环境不自动跟进，按 `docs/OPERATIONS.md` 的例行升级流程重装。

### 3.2 测试与门禁

- `uv run pytest tests/ -q` 全量；黄金快照 `tests/test_golden_snapshot.py` 固化 builder→pipeline→emitter 全链路输出（LaTeX 与 HTML 默认路径各一组），有意变更输出时用 `GOLDEN_REGEN=1` 重生成，人工确认 diff 再提交。
- 集成测试若未关 `use_cache` 可能命中 `~/.cache/arxiv2md-beta` 真实缓存从而绕过 `respx` mock；相关用例对 `fetch_arxiv_html` 用 `use_cache=False`。
- 静态门禁：`ruff check` / `ruff format --check` / `mypy`；`git config core.hooksPath .githooks` 启用提交门禁（gitleaks + pre-commit + ruff + mypy）。hooksPath 不随仓库分发，新 clone 后需手动执行一次。
- 发版：只在 `pyproject.toml` 改 version → `uv sync` → 重装用户级（详见 `docs/OPERATIONS.md`）；`CHANGELOG.md` 记录用户可见变更。
- 结构防线（随缺陷类型固化）：`tests/ir/test_visitor.py`（IR 字段对账）、`tests/test_architecture_deps.py`（依赖无环/分层）、`tests/test_markdown_structure.py`（产物裸 HTML/缺失图/残留宏等）、`tests/ir/builders/test_html_builder.py`（未识别标签不得裸露为 RawBlock）、`tests/ir/test_anchor_closure.py`（内部链接目标必须有锚点且锚点唯一）、`tests/test_flag_threading.py`（CLI 参数必须穿到消费层）。修一类缺陷时优先补一条该类不变式测试，而非只补单点用例。
- verbatim/注释区间统一用 `utils/latex_mask.py::build_latex_ignored_mask`，不得在 sources 或 builders 各写一份掩码实现。

## 四、边界与禁令

- `from __future__ import annotations`；类型注解用 `str | None`（非 `Optional[str]`）。
- Docstring 用 Google 风格；关键设计决策写行内注释并引用审计编号（如 `audit6 B5`）。
- 导入顺序：标准库 → 第三方 → 本地模块。
- src 内禁止裸 `raise ValueError` / `raise RuntimeError`，一律用 `exceptions.py` 的类型化异常（带稳定退出码 1–8、130）；未知 IR 类型必须 raise，不静默丢弃。
- 不手写重试循环（统一用 `network/retry.py`）；不手搓 `PassPipeline`（唯一工厂）；不在 CLI 层重复后处理。
- git：本目录是独立 git 仓库；密钥零入库，提交前 hook 做 secret leak 扫描；hooksPath 不随仓库分发。

## 五、变更记录

- 2026-11-25：`AGENTS.md` 按三件套模板对齐（模块地图移入 `README.md`，规则拆入本文）；新建本文；`README.md` 补完整模块地图、文档地图与权威源指针。
