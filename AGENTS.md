# AGENTS.md - arxiv2md-beta

本文档为 AI 编码助手提供项目背景、架构和开发指南。

## 项目概述

**arxiv2md-beta** 是一个将 arXiv 论文转换为 Markdown 文件的 Python 工具，支持图片下载和插入，以及 HTML 和 LaTeX 两种解析模式。

### 核心功能

- **双解析模式**：
  - HTML 模式（默认）：解析 arXiv HTML 页面，提取内容并转换为 Markdown
  - LaTeX 模式：下载 TeX 源码，使用 pandoc 转换为 Markdown
- **中间表示（IR）管线**：HTML 模式默认走 `ir/` 三层架构（Builder → Transform → Emitter）
- **图片支持**：
  - 自动下载 arXiv TeX Source
  - 提取图片文件（PNG, JPG, PDF, EPS 等）
  - PDF 图片自动转换为 PNG
  - 将图片插入到 Markdown 文件中
- **完善的错误处理**：使用 loguru 进行日志记录，使用 rich 显示进度条与表格

## 技术栈

- **Python**: >= 3.10
- **构建工具**: uv_build (PEP 517, uv 原生后端；版本单源在 pyproject `version`，运行时经 importlib.metadata 解析)
- **主要依赖**:
  - `beautifulsoup4`: HTML 解析
  - `httpx`: 异步 HTTP 客户端
  - `loguru`: 结构化日志
  - `pydantic`: 数据验证和序列化（IR 模型、配置）
  - `rich`: 进度条、表格、CLI 输出
  - `tiktoken`: Token 计数
  - `Pillow`: 图片处理
  - `pdf2image`: PDF 转 PNG
  - `aiofiles`: 异步文件 I/O
  - `typer`: CLI 子命令与全局 `--config` 等
  - `pypandoc` / `TexSoup` (可选): LaTeX 解析

## 项目结构

```
arxiv2md-beta/
├── src/arxiv2md_beta/          # 主源代码目录
│   ├── __init__.py             # 包初始化（版本经 importlib.metadata 解析）
│   ├── exceptions.py           # 类型化异常 + 稳定退出码（1–8, 130）
│   ├── contracts.py            # 跨层契约：ParsedArxivHtml / SectionNode / TexSourceInfo
│   ├── params.py               # ConvertParams（CLI 与 ingestion 共享，避免 ingestion→cli 依赖倒置）
│   ├── __main__.py             # python -m 入口，转调 cli.main
│   ├── cli/                    # Typer 应用与异步编排
│   │   ├── app.py              # Typer：callback + convert / batch / images / paper-yml / config / bibtex；_run_command 统一错误守卫
│   │   ├── convert_cli.py      # convert 命令参数处理
│   │   ├── config_cmd.py       # config 子命令
│   │   │   ├── options.py       # convert/batch 共享的 Typer 选项注解
│   │   └── params.py       # ImagesParams / PaperYmlParams（ConvertParams 在包根 params.py）
│   │   ├── runner/             # 各命令的 asyncio 业务流
│   │   └── output_finalize.py  # 输出收尾 CLI 层：结果 JSON 行 + 摘要打印
│   ├── ir/                     # 中间表示（IR）三层架构
│   │   ├── core.py             # IRNode / InlineIR / BlockIR 基类
│   │   ├── document.py         # DocumentIR / SectionIR / PaperMetadata
│   │   ├── blocks.py           # BlockUnion 类型
│   │   ├── inlines.py          # InlineUnion 类型 + inlines_to_plain_text
│   │   ├── assets.py           # 图片 / SVG 资源
│   │   ├── builders/           # HTML / LaTeX Builder
│   │   │   ├── _algorithm.py   # HTMLBuilder 算法伪代码纯函数（keyword / 嵌套分组）
│   │   │   ├── _display_split.py  # 段落在 display-math 处拆分（两 builder 共享）
│   │   │   ├── _html_extract.py  # HTMLBuilder 通用 HTML 抽取纯函数（math / table / listing）
│   │   │   ├── _math_norm.py   # math LaTeX 规范化正则（双语义命名区分）
│   │   │   ├── _shared.py      # builder 间共享正则/常量（bib-ref 等）
│   │   │   └── _table_spans.py # 表格 span 处理
│   │   ├── emitters/           # Markdown / JSON Emitter（锚点发射由 emitter 的 include_anchors 决定）
│   │   ├── transforms/         # Numbering / SectionFilter / FigureReorder Pass
│   │   ├── resolvers/          # ImageResolver
│   │   └── visitor.py          # IR 树遍历工具（child specs / collectors）
│   ├── html/                   # arXiv HTML 解析
│   │   ├── parser.py           # BeautifulSoup 解析器（→ ParsedArxivHtml，契约在 contracts.py）
│   │   ├── authors.py          # 作者-单位抽取（五种策略 + 启发式关键词表）
│   │   └── degraded.py         # 退化 LaTeXML 输出的文档根/标题/摘要恢复启发式
│   ├── latex/                  # LaTeX 解析
│   │   ├── includes.py         # \input/\include 递归展开
│   │   ├── tex_source.py       # TeX 源下载 / 缓存 / 归档解压（staging swap；契约在 contracts.py）
│   │   └── author_affiliations.py  # TeX 作者-单位解析
│   ├── ingestion/              # 入口编排（四路输入统一 (params, query, sections, dir) 签名）
│   │   ├── __init__.py         # 导出 ingest_paper（= LaTeX 入口）
│   │   ├── orchestrator.py     # IR 管道编排器（远程 HTML 路径，三阶段 run()；接受 runner 预计算的上下文）
│   │   ├── _builders.py        # build_html_document / build_latex_document（共享构建）
│   │   ├── ir_finalize.py      # 共享尾部：FinalizeContext / finalize_ingestion_output（返回 IngestionMetadata）
│   │   ├── persist.py          # 结果落盘业务层：质量门/命名/写盘/PDF/manifest（含 pdf_fallback_output）
│   │   ├── latex.py            # 远程 LaTeX 流程（走 IR）
│   │   ├── local.py            # 本地 TeX/HTML 归档（走 IR）
│   │   └── local_html.py       # 本地 HTML 文件（走 IR）
│   ├── citations/              # 引用解析（bibtex 子命令专用旁路，不接入 convert 主流程）
│   │   ├── models.py
│   │   ├── resolver.py
│   │   ├── formatter.py        # generate_citation_key 及共享 key 清洗函数
│   │   └── html_parser.py
│   ├── images/                 # 图片处理
│   │   ├── processor.py        # process_images_async：下载 / PDF→PNG / TikZ / EPS
│   │   └── extract.py          # 仅提取图片的 CLI/API 入口
│   ├── network/                # HTTP 客户端、arXiv API、Crossref、OpenAlex
│   │   ├── download.py         # 唯一下载原语：状态分类 / 流式 .part 缓存写 / 镜像回退 / TTL 缓存
│   │   └── retry.py            # 共享重试循环（strict_http_retry_loop，指数退避）
│   ├── output/                 # 输出格式化、目录布局、metadata、结构化导出
│   ├── query/                  # 查询解析（parser.py、sections.py）
│   ├── schemas/                # Pydantic 数据模型（IngestionResult / IngestionMetadata / 查询模型）
│   ├── settings/               # 配置加载与 schema
│   └── utils/                  # 日志、进度、文件兼容、text（姓名匹配/去重/括号配平）等辅助函数
├── tests/                      # 测试目录
├── docs/                       # 设计文档（archive/ 为历史评审与计划）
├── pyproject.toml              # 项目配置和依赖
└── README.md                   # 用户文档
```

## 架构设计

### 数据流（IR 模式，HTML 默认）

```
CLI（Typer: arxiv2md-beta convert … / batch …）
    ↓
cli.runner → IngestionOrchestrator
    ↓
_parse_query() → ArxivQuery
    ↓
_fetch_html_and_metadata() 并行下载 HTML + API 元数据
    ↓
parse_arxiv_html() → ParsedArxivHtml
    ↓
HTMLBuilder / LaTeXBuilder → DocumentIR
    ↓
PassPipeline: SectionFilter → Numbering → FigureReorder → Anchor
    ↓
MarkdownEmitter / JsonEmitter → Markdown / JSON
    ↓
写入 Markdown 文件 + paper.yml + 结构化导出
```

### 输入路径（四路，全部走 IR 管线）

四种输入（远程 HTML / 远程 LaTeX / 本地归档 / 本地 HTML）共享同一套
`Builder → PassPipeline → Emitter`，构建入口统一在 `ingestion/_builders.py`
与 `ingestion/orchestrator.py`，收尾统一在 `ingestion/ir_finalize.py`。
`ingest_paper()` 现仅是 LaTeX 入口（HTML 需用 `IngestionOrchestrator`）。

- 已删除的旧实现：`ingestion/html.py`、`ingestion/ir_pipeline.py`、
  `html/markdown.py`、`html/sections.py`、`html/serializers/`、
  `output/formatter.py`、`output/structured_export.py`、
  `latex/parser.py`、`latex/structured.py`、`ir/_legacy_blocks.py`、
  `ir/transforms/anchor.py`、`--legacy` CLI flag、`cache/` 包（仅剩
  陈旧 .pyc）、`schemas/sections.py`（SectionNode 移入 `contracts.py`，
  死字段 `markdown` 一并删除）。
- 剩余技术债见 `docs/architecture.md`「已知技术债」。

## 构建和安装

### 开发安装

项目完全用 uv 管理（uv.lock 锁定、uv_build 后端）：

```bash
# 基础安装（dev group 默认随 uv sync 安装）
uv sync

# 安装 LaTeX 解析支持（需要系统 Pandoc）
uv sync --extra latex

# 知乎浏览器渲染（Playwright）
uv sync --extra browser
```

> 部署/升级/排障（uv tool 用户级 editable 安装、`--with` 清单、知乎浏览器渲染依赖）见 `docs/OPERATIONS.md`——改依赖后用户级环境不会自动跟进，需按其「例行升级流程」重装。

### 系统依赖

- **PDF 转 PNG**: 需要 `poppler-utils`
  ```bash
  sudo apt-get install poppler-utils
  ```

- **LaTeX 解析**: 需要 Pandoc
  ```bash
  sudo apt-get install pandoc
  ```

## 测试

```bash
# 运行所有测试
pytest tests/

# 运行特定测试
pytest tests/test_query_parser.py -v

# 查看覆盖率
pytest tests/ --cov=src/arxiv2md_beta --cov-report=html
```

### 静态检查

```bash
ruff check src/arxiv2md_beta tests
ruff format --check src/arxiv2md_beta tests
mypy src/arxiv2md_beta
```

## 配置

见打包的 `src/arxiv2md_beta/config/default_config.yml` 与 `environments/*.yml`。合并优先级：**命令行 > 环境变量（`ARXIV2MD_BETA__` 嵌套）> 用户 YAML（`ARXIV2MD_BETA_CONFIG_PATH` / `--config`）> 环境 profile > 默认 YAML**。

| 用途 | 示例 |
|------|------|
| 用户配置文件 | `ARXIV2MD_BETA_CONFIG_PATH` 或 `--config path.yml` |
| 逻辑环境 | `app.environment` / `ARXIV2MD_BETA_APP__ENVIRONMENT`（`development` / `production` / `test`） |
| 日志级别 | 默认 INFO；`--verbose` / `-v` 单次强制 DEBUG；或 `ARXIV2MD_BETA_APP__LOG_LEVEL` |
| 日志文件 | 默认每次运行单独落盘：`~/.cache/arxiv2md-beta/logs/YYYY-MM-DD/YYYY-MM-DD-HH-MM-SS-<子命令>-<标签>.log`（含运行命令、逐条耗时、运行结果；`logging.retention_days` 控制保留天数）。`logging.per_run_files: false` 回退旧版单文件滚动日志 |
| 缓存目录 | `ARXIV2MD_BETA_CACHE__DIR`（默认 `~/.cache/arxiv2md-beta`） |
| HTTP 超时 | `ARXIV2MD_BETA_HTTP__FETCH_TIMEOUT_S` |
| 禁用图片 | `--no-images` 或 `ARXIV2MD_BETA_IMAGES__DISABLE` |
| 保留锚点 | 默认不保留；`--include-anchors` 或 `ARXIV2MD_BETA_OUTPUT__INCLUDE_ANCHORS=true` |

## 代码风格指南

### Python 规范

- 使用 `from __future__ import annotations` 支持类型注解
- 类型注解：使用 `str | None` 而非 `Optional[str]`（Python 3.10+）
- 文档字符串：使用 Google 风格
- 导入顺序：标准库 → 第三方库 → 本地模块

## CLI 使用

```bash
# HTML 模式（默认，走 IR 管道）
arxiv2md-beta convert 2501.11120

# LaTeX 模式
arxiv2md-beta convert 2501.11120 --parser latex

# 批量处理
arxiv2md-beta batch inputs.txt -o ./output

# 指定输出目录和元数据
arxiv2md-beta convert 2501.11120 -o ./output --source "ICML" --short "Dreamer3"

# 跳过图片下载
arxiv2md-beta convert 2501.11120 --no-images

# 移除参考文献和目录
arxiv2md-beta convert 2501.11120 --remove-refs

# Section 过滤
arxiv2md-beta convert 2501.11120 --sections "Abstract,Introduction,Method"
arxiv2md-beta convert 2501.11120 --section-filter-mode exclude --sections "References,Appendix"

# 保留 <a id="..."></a> 锚点（默认不保留）
arxiv2md-beta convert 2501.11120 --include-anchors

# 仅提取图片
arxiv2md-beta images 2501.11120 -o ./img_out

# paper.yml 更新/生成
arxiv2md-beta paper-yml 2501.11120 -o ./paper.yml

# 配置验证/初始化
arxiv2md-beta config validate
arxiv2md-beta config init
```

## Python API 使用

```python
import asyncio
from pathlib import Path

from arxiv2md_beta.ingestion import ingest_paper
from arxiv2md_beta.params import ConvertParams
from arxiv2md_beta.query import parse_arxiv_input

async def main():
    query = parse_arxiv_input("2501.11120")
    params = ConvertParams(
        input_text="2501.11120",
        parser="latex",
        output="output",
        source="Arxiv",
        short=None,
        no_images=False,
        remove_refs=False,
        remove_inline_citations=False,
        section_filter_mode="exclude",
        sections=None,
        section=None,
        include_tree=True,
    )
    result, metadata = await ingest_paper(params, query, [], Path("output"))
    print(result.content)

asyncio.run(main())
```

## 输出格式

输出目录命名格式：`[Date]-[Source]-[Short]-[Paper Name]/`

例如：`20250115-Arxiv-Dreamer3-Learning-Predictive-Models/`

目录内包含：
- `[Date]-[Source]-[Short]-[Paper Name].md`: Markdown 文件
- `[Date]-[Source]-[Short]-[Paper Name].pdf`: PDF 文件（若下载成功）
- `images/`: 提取的图片
- `paper.yml`: 论文元数据

## 开发注意事项

- 所有网络请求都使用 `httpx.AsyncClient` 进行异步处理
- 缓存使用文件系统，基于修改时间判断 freshness
- 使用 `loguru` 进行日志记录，支持彩色输出
- Pydantic 模型定义在 `schemas/` 与 `ir/` 目录，用于数据验证和序列化
- 默认 HTML 模式已迁移到 IR 管道；新增功能请优先在 `ir/` 中实现
- 提交前本地 hook 会运行 secret leak 扫描与 `pre-commit run`
