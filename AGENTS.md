# AGENTS.md — arxiv2md-beta

本文档为 AI 编码助手与开发者提供项目背景、模块地图和开发指南。架构深度解析见 [`docs/architecture.md`](docs/architecture.md)，用户用法见 [`README.md`](README.md)。

## 项目概述

**arxiv2md-beta** 是将 arXiv 论文转换为 Markdown 的 Python 工具：HTML 与 LaTeX 两种解析模式、图片下载插入、结构化 JSON 导出，以及微信公众号 / 知乎专栏 / 通用博客页抓取。

- **按数据流分层的包组织**：`network`（取源）→ `sources`（源适配：解析为契约对象）→ `ir`（构建/变换/发射）→ `ingestion`（论文编排）→ `output`（落盘）；`web/` 是与论文管线并行的独立抽取旁路。
- **新增功能请优先在 `ir/` 中实现**（新 Pass、新 Emitter、或 Builder 内抽取）。
- 错误处理：loguru 日志（按次落盘）、Rich 进度条与表格、类型化异常 + 稳定退出码。

## 技术栈

- **Python**: >= 3.10
- **构建**: uv + uv_build（PEP 517）；版本单源在 pyproject `version`，运行时经 `importlib.metadata` 解析
- **主要依赖**: `beautifulsoup4`（HTML 解析）、`httpx`（异步 HTTP）、`pydantic`（IR 模型与配置）、`typer`（CLI）、`rich`（进度/表格）、`loguru`（日志）、`tiktoken`（token 计数）、`Pillow` / `pdf2image`（图片）、`aiofiles`（异步 IO）、`trafilatura` / `markdownify`（Web 抽取）
- **可选**: `pypandoc` + 系统 Pandoc（LaTeX 模式）、`TexSoup`（TeX 分析）、`playwright`（知乎等 JS 挑战站点，`browser` extra）

## 模块地图

```
src/arxiv2md_beta/
├── __init__.py            # 包初始化（__version__ 经 importlib.metadata 解析）
├── __main__.py            # python -m 入口，转调 cli.main
├── exceptions.py          # 类型化异常 + 稳定退出码（1–8, 130）
├── contracts.py           # 跨层契约：ParsedArxivHtml / SectionNode / TexSourceInfo
├── params.py              # ConvertParams（CLI 与 ingestion 共享，避免 ingestion→cli 依赖倒置）
│
├── cli/                   # 入口层（Typer；只做参数解析与编排调用，业务在 runner）
│   ├── app.py             # 命令注册：convert / batch / paper-yml / images / bibtex / search / config；统一错误守卫
│   ├── options.py         # convert/batch 共享的 Typer 选项注解
│   ├── convert_cli.py     # convert 命令参数处理
│   ├── search_cmd.py      # search 子命令（arXiv 检索）
│   ├── config_cmd.py      # config show / validate / init
│   ├── params.py          # ImagesParams / BibtexParams / PaperYmlParams（ConvertParams 在包根 params.py）
│   ├── output_finalize.py # 输出收尾 CLI 层：结果 JSON 行 + 摘要打印 + finalize_convert_output
│   └── runner/            # 各命令的 asyncio 业务流（convert / batch / images / paper_yml / bibtex）
│
├── network/               # 取源层：HTTP 与远端 API（统一重试原语在 retry.py）
│   ├── http.py            # 共享 httpx.AsyncClient 单例（跨 event loop 重建、优雅关闭）
│   ├── retry.py           # request_with_retries（not_found 哨兵）/ strict_http_retry_loop / 指数退避
│   ├── download.py        # 唯一下载原语：状态分类 / 流式 .part 缓存 / TTL 缓存 / 镜像回退
│   ├── fetch.py           # ar5iv/arXiv HTML 抓取
│   ├── mirror.py          # export.arxiv.org 镜像 URL
│   ├── arxiv_api.py       # Atom API 元数据（含 Atom-feed BibTeX 生成，surname 工具来自 utils.text）
│   ├── arxiv_search.py    # search 子命令查询
│   ├── arxiv_abs_html.py  # abs 页抓取（作者提示）
│   ├── crossref_api.py    # DOI 富化（正负双缓存磁盘 + TTL；瞬时失败不缓存）
│   ├── openalex_api.py    # OpenAlex 机构查询
│   └── author_enrichment.py   # abs 提示 + OpenAlex 机构补全合并
│
├── sources/               # ★ 源适配层：格式感知解析 → 契约对象（network 之后、ir 之前）
│   ├── html/              # arXiv/ar5iv HTML 解析
│   │   ├── parser.py      #   BeautifulSoup → ParsedArxivHtml（契约在 contracts.py）
│   │   ├── authors.py     #   作者-单位抽取（五种策略 + 启发式关键词表）
│   │   ├── degraded.py    #   退化 LaTeXML 输出的文档根/标题/摘要恢复启发式
│   │   └── svg_repair.py  #   SVG 修复
│   └── latex/             # TeX 源处理
│       ├── tex_source.py  #   TeX 源下载 / 缓存 / 归档解压（staging swap；契约 TexSourceInfo）
│       ├── includes.py    #   \input/\include/\lstinputlisting 递归展开（循环引用/缺失文件处理）
│       ├── author_affiliations.py # TeX 作者-单位解析（排除标题/机构区 logo）
│       └── enrichment.py  #   TeX 机构富化编排（settings 门 + 下载 + 合并；convert 与 paper-yml 共用）
│
├── ir/                    # ★ IR 中间表示（三层架构，统一公开 API 在 __init__.py）
│   ├── core.py            # IRNode / InlineIR / BlockIR 基类（extra="forbid" 单点配置）
│   ├── document.py        # DocumentIR / SectionIR / PaperMetadata / AuthorIR / FootnoteIR
│   ├── blocks.py          # 11 种块节点 + BlockUnion
│   ├── inlines.py         # 9 种行内节点 + InlineUnion + inlines_to_plain_text
│   ├── assets.py          # ImageAsset / SvgAsset / OtherAsset
│   ├── visitor.py         # walk() / IRVisitor / NodeCounter 等（_CHILD_SPECS 有守护测试）
│   ├── builders/          # 前端桥：sources 契约对象 → DocumentIR（唯一允许接触格式的 ir 成员）
│   │   ├── html.py        #   HTMLBuilder（消费 ParsedArxivHtml，内部调 sources.html.parser）
│   │   ├── latex.py       #   LaTeXBuilder（pypandoc → Pandoc AST → IR）
│   │   ├── base.py        #   IRBuilder 抽象基类
│   │   ├── _algorithm.py  #   算法伪代码抽取纯函数（keyword / 嵌套分组）
│   │   ├── _display_split.py  # 段落在 display-math 处拆分（双 builder 共享）
│   │   ├── _html_extract.py   # HTML 通用抽取纯函数（math / table / listing）
│   │   ├── _math_norm.py  #   math LaTeX 规范化正则
│   │   ├── _shared.py     #   builder 间共享正则/常量（bib-ref 等）
│   │   └── _table_spans.py#   表格 span 处理
│   ├── transforms/        # 中端：DocumentIR → DocumentIR（就地变异，每文档跑一次）
│   │   ├── pipeline.py    #   build_default_pipeline：唯一管线工厂（顺序敏感，见架构文档）
│   │   ├── numbering.py   #   SectionNumberingPass（latex 节号）+ NumberingPass（编号+锚点+链接重定向，单一来源）
│   │   ├── section_filter.py  # SectionFilterPass + split_ir_sections（main/refs/appendix 三分）
│   │   ├── figure_reorder.py  # 图移到首次引用处（caption 模式 + LaTeX \ref）
│   │   ├── _anchors.py    #   slugify / unique_slug
│   │   └── base.py        #   IRPass / PassPipeline
│   ├── emitters/          # 后端：DocumentIR → 目标格式（未知类型 raise，不静默丢）
│   │   ├── markdown.py    #   MarkdownEmitter（linked_citations / remove_inline_citations / 脚注文末定义）
│   │   ├── json_emitter.py#   JsonEmitter → paper.{meta,document,assets,graph}.json
│   │   ├── escapes.py     #   Markdown 转义共享
│   │   └── base.py        #   IREmitter 抽象基类
│   └── resolvers/images.py    # ImageResolver：构建期图片路径多策略回退（exact→stem→index→path_map）
│
├── ingestion/             # ★ 论文编排层（四路论文输入统一 (params, query, sections, dir) 签名）
│   ├── __init__.py        # 导出 ingest_paper（= 远程 LaTeX 入口；HTML 用 Orchestrator）
│   ├── orchestrator.py    # IngestionOrchestrator：远程 HTML 三阶段 run()，CPU 步骤 to_thread 卸载
│   ├── latex.py           # 远程 LaTeX 流程（ingest_paper）
│   ├── local.py           # 本地 TeX/HTML 归档（自动探测）
│   ├── local_html.py      # 本地 HTML 文件
│   ├── build/             # 共享构建原语
│   │   ├── builders.py    #   build_html_document / build_latex_document（四路共享的 Builder+管线调用）
│   │   └── files.py       #   统一图片复制
│   └── finalize/          # 共享收尾
│       ├── finalize.py    #   ir 尾部：emit_split_markdown + run_structured_export → IngestionMetadata
│       └── persist.py     #   落盘业务层：质量门/命名/写盘/PDF/manifest（含 pdf_fallback_output）
│
├── web/                   # ★ Web 文章旁路（微信/知乎/通用博客；独立于论文 IR 管线）
│   ├── ingest.py          # ingest_web_article → <slug>/index.md（trafilatura / 专用抽取器）
│   ├── browser.py         # Playwright 无头渲染（channel="chrome"，知乎 403 降级）
│   └── constants.py       # CHROME_USER_AGENT 单一来源
│
├── images/                # 图片处理
│   ├── processor.py       # process_images_async（唯一入口）：下载 / PDF→PNG(进程池) / TikZ / EPS
│   └── extract.py         # 仅提取图片的 CLI/API 入口（images 子命令）
│
├── output/                # ★ 输出层（后处理单次单层）
│   ├── layout.py          # 三种命名方案（arxiv-ym / paper-pipeline / classic）
│   ├── manifest.py        # paper.manifest.json + download_manifest.json（原子重写）
│   ├── quality_gate.py    # stub 质量门（字节数 + token 数）
│   ├── markdown/          # Markdown 渲染辅助
│   │   ├── postprocess.py #   finalize_markdown：唯一后处理（emit 后单次应用）
│   │   ├── utils.py       #   Markdown 工具
│   │   └── front_matter.py#   paper.md 扁平 YAML front matter
│   └── metadata/          # 元数据 sidecar
│       ├── paper_yml.py   #   paper.yml v2 生成/深度合并/迁移
│       └── paper_yml_path.py  # paper.yml 路径解析
│
├── citations/             # bibtex 子命令专用旁路（不接入 convert 主流程）
│   ├── models.py / resolver.py / formatter.py / html_parser.py
│
├── query/                 # 输入解析
│   ├── parser.py          # arXiv ID / URL / 本地路径解析
│   ├── web_urls.py        # Web URL 判别（arxiv / wechat / zhihu / generic）
│   └── sections.py        # --sections 解析
│
├── schemas/               # 数据模型与 JSON Schema
│   ├── ingestion.py       # IngestionResult / IngestionMetadata
│   ├── structured.py      # SCHEMA_VERSION="2.0" + coarse 导出模型
│   ├── query.py           # 查询模型（LocalQueryBase 等）
│   └── json/              # paper.meta / paper.document JSON Schema 文件
│
├── settings/              # 配置加载
│   ├── loader.py          # 深度合并链（手写 deep_merge，列表替换）
│   └── schema.py          # 12 个配置 section 的 Pydantic 模型
│
├── config/                # 打包的 default_config.yml（uv_build 自动收进 wheel）
│
└── utils/                 # 基础工具：logging_config、progress、performance(timed_operation)、
                           # text(姓名匹配/去重/括号配平/citation 姓氏提取)、atomic_io、concurrency、arxiv_ids 等
```

## 架构速览

详细设计（数据流、管线顺序、异常体系、设计约束、技术债）见 [`docs/architecture.md`](docs/architecture.md)。核心事实速记：

- **数据流分层**：`cli → ingestion/web → {network → sources → ir → output}`。包间依赖无环；`ir/builders` 是唯一允许接触格式细节的 ir 成员（前端桥，依赖 sources 按设计）。
- **唯一管线工厂** `ir/transforms/pipeline.py::build_default_pipeline(parser=…)`，实际顺序：
  `[latex: SectionNumbering] → [SectionFilter?] → [remove_refs 过滤] → Numbering（编号+锚点+链接重定向，单一来源）→ FigureReorder`。
  没有独立 `AnchorPass`（已并入 `NumberingPass`）。
- **四条论文路径共享**构建（`ingestion/build/builders.py`）与收尾（`ingestion/finalize/`）；落盘统一 `finalize/persist.py`。
- **统一重试**在 `network/retry.py`；「确认 404」与「重试耗尽」用哨兵区分，Crossref 负缓存只吃前者。
- **后处理单次单层**：`output/markdown/postprocess.py::finalize_markdown` 在 emission 层应用一次，CLI 层不重复。

## 构建和安装

项目完全用 uv 管理（uv.lock 锁定、uv_build 后端）：

```bash
uv sync                     # 基础安装（dev group 默认随 uv sync 安装）
uv sync --extra latex       # LaTeX 解析支持（需系统 Pandoc）
uv sync --extra browser     # 知乎浏览器渲染（Playwright）
```

系统依赖：`poppler-utils`（PDF 转 PNG）、`pandoc`（LaTeX 模式）。

> 部署/升级/排障（uv tool 用户级 editable 安装、`--with` 完整清单、知乎浏览器渲染）见 `docs/OPERATIONS.md`——改依赖后用户级环境不会自动跟进，需按其「例行升级流程」重装。

## 测试

```bash
uv run pytest tests/ -q                        # 全部（当前基线 968 passed / 3 skipped）
uv run pytest tests/test_query_parser.py -v    # 特定文件
GOLDEN_REGEN=1 uv run pytest tests/test_golden_snapshot.py   # 重新生成黄金快照（有意变更输出时）
uv run pytest tests/ --cov=src/arxiv2md_beta --cov-report=html
```

黄金快照固化 builder→pipeline→emitter 全链路输出；变更输出后 regen，人工确认 diff 再提交。集成测试注意 `use_cache` 会命中真实缓存绕过 `respx` mock。

## 静态检查与门禁

```bash
ruff check src/arxiv2md_beta tests
ruff format --check src/arxiv2md_beta tests
mypy src/arxiv2md_beta
```

`git config core.hooksPath .githooks` 启用提交门禁（gitleaks + pre-commit + ruff + mypy）。hooksPath 不随仓库分发，新 clone 后需手动执行一次。

## 配置

见打包的 `src/arxiv2md_beta/config/default_config.yml` 与 `environments/*.yml`（schema 在 `settings/schema.py`）。合并优先级：**命令行 > 环境变量（`ARXIV2MD_BETA_` 前缀、`__` 嵌套）> 用户 YAML（`--config` / `ARXIV2MD_BETA_CONFIG_PATH`）> 环境 profile > 默认 YAML**。

| 用途 | 示例 |
|------|------|
| 用户配置文件 | `ARXIV2MD_BETA_CONFIG_PATH` 或 `--config path.yml` |
| 逻辑环境 | `app.environment` / `ARXIV2MD_BETA_APP__ENVIRONMENT`（`development` / `production` / `test`） |
| 日志级别 / 文件 | 默认 INFO；`--verbose` 单次 DEBUG；`ARXIV2MD_BETA_APP__LOG_LEVEL`。按次落盘 `~/.cache/arxiv2md-beta/logs/YYYY-MM-DD/…-<子命令>-<标签>.log`（`logging.retention_days`） |
| 缓存目录 | `ARXIV2MD_BETA_CACHE__DIR`（默认 `~/.cache/arxiv2md-beta`） |
| HTTP 超时 / 限速 | `ARXIV2MD_BETA_HTTP__FETCH_TIMEOUT_S` / `HTTP__MAX_REQUESTS_PER_SECOND` |
| 禁用图片 | `--no-images` 或 `ARXIV2MD_BETA_IMAGES__DISABLE` |
| 锚点 / 引用链接 / front matter | `output.include_anchors` / `output.linked_citations` / `output.md_front_matter` |

## 代码风格指南

- `from __future__ import annotations`；类型注解用 `str | None`（非 `Optional[str]`）
- 文档字符串 Google 风格；关键设计决策写行内注释并引用审计编号（如 `audit6 B5`）
- 导入顺序：标准库 → 第三方 → 本地模块
- src 内禁止裸 `raise ValueError/RuntimeError`——用 `exceptions.py` 的类型化异常（带退出码）
- 未知 IR 节点类型必须 raise（`EmitterError`），不静默丢弃
- 版本号只在 pyproject 改；发版流程见 `docs/OPERATIONS.md`（改 version → `uv sync` → 重装用户级）

## 开发注意事项

- 所有网络请求走 `httpx.AsyncClient`；重试用 `network/retry.py` 原语，不要手写重试循环
- 缓存基于 mtime TTL（`network/download.py::is_cache_fresh`）；Crossref 有独立正负双缓存
- Pass 就地变异 `DocumentIR` 且非纯函数——每文档只跑一次；需保留原貌先 `deepcopy`
- `build_default_pipeline` 是唯一管线来源，新路径不得手搓 `PassPipeline`
- 包组织遵循数据流分层：新取源逻辑进 `sources/`，新输出格式进 `ir/emitters/` + `output/`，Web 抽取进 `web/`；新增包间依赖前先对照 AGENTS.md 的分层方向
- 新增可选依赖后，用户级 `uv tool` 环境不会自动获得——按 `docs/OPERATIONS.md` 重装（`--with` 清单要全）
- Pydantic 模型：跨层契约在 `contracts.py`，导出模型在 `schemas/`，IR 在 `ir/`
- 提交前本地 hook 会运行 secret leak 扫描与 `pre-commit run`；CHANGELOG 记录用户可见变更
