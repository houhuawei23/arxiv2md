# arxiv2md-beta

将 arXiv 论文转换为 Markdown 文件的 Python 工具，支持图片下载和插入，以及 HTML 和 LaTeX 两种解析模式。

## 功能特性

- **IR 中间表示系统**：三段式编译器架构
  - **前端 (Builder)**：HTML → `DocumentIR`（保底 RawBlock 保留原始格式）
  - **中端 (Transform)**：可组合的 Pass 管线（编号、锚点、图片重排、章节过滤...）
  - **后端 (Emitter)**：`DocumentIR` → Markdown / JSON / 纯文本
- **多源支持**：
  - arXiv 论文（ID 或 URL）
  - 本地 HTML 文件（Science.org、IEEE、ACM 等保存的论文）
  - 本地 arXiv 归档（tar.gz）
  - **Web 文章**（任意 `http(s)` URL，非 arXiv）：
    - 微信公众号文章（`mp.weixin.qq.com`）：`#js_content` 抽取、`data-src` 懒加载修复、`code-snippet` 带语言围栏、图片本地化（空 Referer 绕防盗链）
    - 通用博客页：trafilatura 主内容抽取 → mega-paragraph/空结果自动降级 markdownify 整页（表格保留原始 HTML）
    - 博客风格输出：`<slug>/index.md`（YAML front matter）+ `images/`，图片全部本地化、链接重写为相对路径
- **双解析模式**：
  - HTML 模式（默认）：解析 arXiv HTML 页面或本地 HTML 文件
  - LaTeX 模式：下载 TeX 源码，使用 pandoc 转换为 Markdown
- **图片支持**：
  - 自动下载 arXiv TeX Source
  - 提取图片文件（PNG, JPG, PDF, EPS 等）
  - PDF 图片自动转换为 PNG
  - 将图片插入到 Markdown 文件中
  - **与 ar5iv 对齐**：HTML 中插图常为 `x1.png`、`x2.png` 等匿名文件名；TeX 侧在统计 `\includegraphics` 时会排除 `\icmltitle{…}` / `\title{…}` 以及 **`\affiliation[…]{…}`** 内的机构 logo（fairmeta 等模板），避免与正文 Figure 序号错位；正文图在可用时按 `<img src>` 与 TeX 输出文件名匹配
- **性能优化**：
  - HTTP 连接池复用：减少批量处理时的连接建立开销
  - HTML 与 arXiv API 元数据并行获取，减少网络等待
  - 图片异步并行处理：IR HTML 路径使用 `ProcessPoolExecutor`，普通图片使用线程池并发
  - IR builder 直接复用 `ParsedArxivHtml`，避免完整 HTML 被 BeautifulSoup 重复解析
  - 正则表达式预编译：提升 HTML/LaTeX 解析性能
  - 异步文件 I/O：避免文件操作阻塞事件循环
  - tiktoken encoding 缓存，避免重复加载
  - 关键路径性能监控：内置 `timed_operation` 上下文管理器
- **专业鲁棒**：
  - 完善的错误处理和异常处理
  - 使用 loguru 进行日志记录
  - 使用 [Rich](https://github.com/Textualize/rich) 显示下载与批处理进度
  - 清晰的类型注释和代码注释

## 安装

项目完全使用 [uv](https://docs.astral.sh/uv/) 管理（依赖锁定 `uv.lock`、构建后端 `uv_build`）。开发环境：

```bash
uv sync                        # 基本依赖 + dev 工具链（默认装 dev group）
uv sync --extra browser        # 另装 Playwright（知乎专栏等 JS 挑战站点）
```

运行：

```bash
uv run arxiv2md-beta --version
```

### 安装 LaTeX 解析支持（可选）

LaTeX 解析模式需要 `pypandoc`，它依赖于系统安装的 Pandoc：

```bash
# 安装 Pandoc（Ubuntu/Debian）
sudo apt-get install pandoc

# 安装 Python 依赖
uv sync --extra latex
```

或者使用 `pypandoc_binary`（自带 Pandoc）：

```bash
uv pip install pypandoc_binary
```

### 知乎专栏等 JS 挑战站点（可选 browser extra）

知乎专栏（`zhuanlan.zhihu.com`）对纯 HTTP 客户端返回 403 反爬挑战页，需要无头浏览器渲染。Playwright 为可选依赖：

```bash
uv sync --extra browser
```

用户级工具安装（`uv tool install` 不支持 `--extra`，用 `--with`）见 [`docs/OPERATIONS.md`](docs/OPERATIONS.md)。

有系统 Google Chrome 时无需 `playwright install chromium`。缺失时工具报错并给出安装指引。

**部署、升级与排障的实操手册（uv tool 用户级安装注意事项、例行升级流程）见 [`docs/OPERATIONS.md`](docs/OPERATIONS.md)。**

### 开发者：启用本地提交门禁

克隆后执行一次（hooksPath 不随仓库分发，新 clone 默认静默无门禁）：

```bash
git config core.hooksPath .githooks
```

启用后每次提交都会运行 ruff、mypy 与密钥扫描。

## 使用方法

### 基本用法

子命令 **`convert`** 将论文转为 Markdown；**`batch`** 从文件批量执行与 `convert` 相同的转换；**`images`** 仅拉取并处理 TeX 中的图片（用于测试图片管线）。

```bash
# HTML 模式（默认）
arxiv2md-beta convert 2501.11120

# LaTeX 模式
arxiv2md-beta convert 2501.11120 --parser latex

# 指定输出根目录（其下会再建日期-标题子目录）
arxiv2md-beta convert 2501.11120 -o ./out

# 跳过图片下载
arxiv2md-beta convert 2501.11120 --no-images

# 本地 HTML 文件（如 Science.org、IEEE 等保存的论文）
arxiv2md-beta convert ./paper.html -o ./out

# 微信公众号文章 / 知乎专栏 / 任意博客页（URL 判别路由，输出 <slug>/index.md + images/）
arxiv2md-beta convert "https://mp.weixin.qq.com/s/o-fWqG46Tw_4BgZKoPxf9w" -o ./blogs
arxiv2md-beta convert "https://zhuanlan.zhihu.com/p/2065227313973825752" -o ./blogs  # 需 browser extra
arxiv2md-beta convert "https://people.idsia.ch/~juergen/recursive-self-improvement.html" -o ./blogs

# 批量：ids.txt 每行一个 ID/URL/本地路径（# 开头与空行忽略）
arxiv2md-beta batch ids.txt -o ./out --no-images --max-concurrency 2

# 仅提取图片到目录（无 Markdown）
arxiv2md-beta images 2501.11120 -o ./img_test
```

**迁移说明**：旧版省略子命令的写法（如 `arxiv2md-beta 2501.11120`）已改为必须写 `convert`（或 `images` / `batch`）。

### 命令行参数（`convert`）

全局选项（写在子命令前）：`--config`、`--env` / `-E`、`--verbose` / `-v`（输出 DEBUG 日志）、`--force-reload`。

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `INPUT` | arXiv ID、URL、本地归档路径或本地 HTML 文件 | - |
| `--parser` | 解析模式：`html` 或 `latex` | 配置中 `cli_defaults.parser` |
| `--output`, `-o` | 输出根目录 | 配置中 `cli_defaults.output_dir` |
| `--no-images` | 不下载/插入图片（仅 HTML 模式） | False |
| `--remove-refs` | 移除参考文献 | False |
| `--remove-inline-citations` | 移除内联引用 | False |
| `--section-filter-mode` | 过滤模式：`include` 或 `exclude` | `exclude` |
| `--sections` | 逗号分隔的 section 过滤 | - |
| `--section` | 可重复的 section 标题 | - |
| `--include-tree` | 输出 section 树 | False |
| `--emit-result-json` | 打印一行 `ARXIV2MD_RESULT_JSON=...`（含 `paper_output_dir`） | False |
| `--structured-output` | 在论文目录旁写入版本化 JSON：`none` \| `meta` \| `document` \| `full` \| `all` (schema v2.0, 全类型 IR 块结构) | `none` |
| `--emit-graph-csv` | 与 `all` 联用，额外输出 `paper.graph.nodes.csv` / `paper.graph.edges.csv` | False |
| `--download-pdf` / `--skip-pdf-download` | 是否在输出目录下载 arXiv PDF | True |
| `--include-anchors` / `--no-include-anchors` | 输出 `<a id="...">` 锚点（仅在显式传参时覆盖 YAML/env 配置） | 配置中 `output.include_anchors` |
| `--linked-citations` / `--no-linked-citations` | 内联引用渲染为 `[N](#ref-N)` 链接 | 配置中 `output.linked_citations` |
| `--naming-scheme` | 输出命名方案：`arxiv-ym` / `paper-pipeline` / `classic` | 配置中 `output_naming.naming_scheme` |
| `--force`, `-f` | 忽略幂等检查，强制重新转换 | 关闭 |
| `--allow-stub` | 内容低于 stub 阈值时仍写出（默认报错，退出码 5） | 关闭 |

**幂等 / 断点续传**：转换前会扫描输出目录下 `.arxiv2md-paper` 标记，若该论文（identity = arXiv ID，含版本号）已有完成的转换（含非空 Markdown）则直接跳过。重跑同一 `batch` 清单即可断点续传。

**stub 质量门**：写 `paper.md` 前校验内容字节数（`output.stub_min_bytes`，默认 5000）与 token 数（`output.stub_min_tokens`，默认 1000），不达标抛 `EmptyContentError`（退出码 5），`--allow-stub` 放行。

**TeX 失败 PDF 兜底**（`--parser latex`）：TeX 源损坏/缺失时自动下载 arXiv PDF 到输出目录并提示 mineru-parse 命令，退出码 7（`PdfFallbackCompleted`）；不写 Markdown。

**退出码**：`0` 成功 | `1` 未分类失败 | `2` 输入错误 | `3` 下载失败 / ID 不存在 | `4` 解析转换失败 | `5` 空内容（stub）被拒 | `6` 图片处理失败 | `7` PDF 兜底完成（无 Markdown） | `8` 本地存储/缓存失败 | `130` 用户中断。

### 命令行参数（`batch`）

与 `convert` 使用相同的解析与输出相关选项（`--parser`、`--output`、`--no-images`、`--structured-output`、`--force`、`--allow-stub` 等）。额外参数：

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `INPUT_FILE` | 每行一个 INPUT（与 `convert` 的 INPUT 相同）；以 `#` 开头的行视为注释 | - |
| `--max-concurrency`, `-j` | 最大并发转换数 | `3` |
| `--delay-seconds` | 从第二条任务起，每条任务开始前休眠的秒数（礼貌限流） | `0` |
| `--fail-fast` | 遇到首个错误即停止；默认处理完所有行并汇总 | 关闭 |

结束时在终端打印 Rich 汇总表（status：`ok` / `error` / `skip-done` 已完成跳过 / `duplicate` 重复行去重 / `pdf-fallback`）；重复 ID 只转换一次。若有任一项失败，进程退出码为 `1`。请合理设置并发，避免对 arXiv 造成过大压力。

### 产物自描述 manifest

- **每篇论文目录**内写 `paper.manifest.json`：arXiv ID、标题、来源 URL、PDF 路径、字数/字节/token 估算、耗时、状态（`ok` / `allowed_stub` / `pdf_fallback`）、工具版本。
- **batch 结束后**在输出根增量维护 `download_manifest.json`（totals + entries，原子重写）；中断后重跑会预填已完成条目并只重试其余。

### `search` 子命令

转换前核对 arXiv ID（不要凭记忆写 ID）：

```bash
arxiv2md-beta search "fourier neural operator" --field ti --max-results 5
arxiv2md-beta search "attention is all you need" --author Vaswani --json
```

查询默认加引号按短语匹配（`--field` 选 `ti`/`all`/`abs`）；已含 arXiv 字段语法（如 `ti:"..." AND cat:cs.LG`）的查询原样透传。批量搜索建议设置限速 `ARXIV2MD_BETA_HTTP__MAX_REQUESTS_PER_SECOND=0.33`。

### 结构化 JSON（`paper.*.json`）

与 `paper.yml` 并行，可用 `--structured-output` 导出机器可读、带 `schema_version`（当前为 `2.0`）的接口，便于检索、图模型与下游脚本：

| 文件 | 说明 |
|------|------|
| `paper.meta.json` | arXiv 标识、标题、作者、日期、URL、工具版本、`content_sha256` |
| `paper.document.json` | 章节树 + **全类型 IR 块结构**（paragraph 含 inlines、figure 含 images/caption、table 含 headers/rows 等） |
| `paper.assets.json` | 图片路径与 TeX stem 映射（`full` / `all`） |
| `paper.bib.json` | 参考文献占位（当前为空列表，预留 Phase D） |
| `paper.graph.json` | 异构图节点/边（`all`，节点类型：paper / section / block / asset） |

> **v2.0 改进**：自 v0.9.0 起，`paper.document.json` 中的 sections 直接内嵌其 blocks（含完整类型信息），不再使用分离的 `blocks[]` + `text_plain`/`text_md` 模型。

JSON Schema 随包提供：`arxiv2md_beta/schemas/json/paper.meta.schema.json`、`paper.document.schema.json`。

根目录侧车 `.arxiv2md-result-<id>.json` 在启用结构化导出时会额外包含 `schema_version` 与 `structured_paths`（相对论文目录的路径表）。

示例：

```bash
arxiv2md-beta convert 2501.14622 --structured-output all --emit-graph-csv -o ./out
```

### Python API

**旧 API（仍可用，内部未变）：**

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

**新 IR API：手工构建、变换、导出**

```python
from arxiv2md_beta.ir import (
    # 数据模型
    DocumentIR, PaperMetadata, SectionIR,
    ParagraphIR, TextIR, EmphasisIR, LinkIR, CodeIR,
    # 前端
    HTMLBuilder,
    # 中端
    PassPipeline, NumberingPass, AnchorPass, FigureReorderPass,
    # 后端
    MarkdownEmitter,
)

# 1. HTML → DocumentIR
with open("paper.html") as f:
    html = f.read()
doc = HTMLBuilder().build(html, arxiv_id="2501.12345")

# 2. 变换管线
doc = (
    PassPipeline()
    .add(NumberingPass())         # figure/table/equation 顺序编号
    .add(FigureReorderPass())     # 图片移到首次引用处
    .add(AnchorPass())            # 稳定锚点
    .run(doc)
)

# 3. DocumentIR → Markdown
md = MarkdownEmitter().emit(doc)
```

**遍历/分析 IR 树：**

```python
from arxiv2md_beta.ir import walk, NodeCounter, IRVisitor

# 内置：统计各类型节点数量
counter = NodeCounter()
walk(doc, counter)
print(counter.counts)  # {"document": 1, "paragraph": 12, "text": 45, ...}

# 自定义 Visitor
class FigureCollector(IRVisitor):
    def __init__(self):
        self.ids = []
    def visit_figure(self, node):
        self.ids.append(node.figure_id)
    def visit_default(self, node):
        pass

fc = FigureCollector()
walk(doc, fc)
print(fc.ids)  # ["figure-1", "figure-2"]
```

**IR 数据模型（Pydantic v2，discriminated union）：**

```python
# JSON 往返无损
json_str = doc.model_dump_json(indent=2)
doc2 = DocumentIR.model_validate_json(json_str)

# 所有节点类型通过 type: Literal[...] 字段自动分发
# 9 种 Inline: text, emphasis, link, math, image_ref, superscript, subscript, break, raw_inline
# 11 种 Block:  paragraph, heading, figure, table, list, code, equation, blockquote, algorithm, rule, raw_block
```

## 项目结构

```
arxiv2md-beta/
├── src/
│   └── arxiv2md_beta/
│       ├── __init__.py
│       ├── __main__.py           # python -m 入口（转调 cli.main）
│       ├── cli/                  # Typer CLI
│       ├── network/              # fetch、http（httpx）、API
│       ├── query/                # arXiv ID / URL 解析
│       ├── output/               # layout、formatter、metadata
│       ├── images/               # 图片下载与处理
│       ├── html/                 # HTML 解析（parser、markdown、sections）
│       ├── latex/                # LaTeX 解析（parser、tex_source）
│       ├── ingestion/            # 编排层（pipeline、orchestrator、latex、local）
│       ├── citations/            # 参考文献解析与 BibTeX
│       ├── params.py             # ConvertParams（CLI 与编排层共享）
│       ├── config/               # 默认配置 YAML
│       ├── settings/             # Pydantic 配置加载
│       ├── schemas/              # 数据模型与 JSON Schema
│       ├── ir/                   # ★ IR 中间表示系统
│       │   ├── __init__.py       #   统一公开 API
│       │   ├── core.py           #   IRNode / InlineIR / BlockIR / AssetIR 基类
│       │   ├── inlines.py        #   9 种行内节点 + InlineUnion
│       │   ├── blocks.py         #   11 种群级节点 + BlockUnion
│       │   ├── document.py       #   SectionIR / PaperMetadata / DocumentIR
│       │   ├── assets.py         #   ImageAsset / SvgAsset / OtherAsset
│       │   ├── visitor.py        #   IRVisitor / IRWalker / walk()
│       │   ├── builders/         #   前端: HTML → DocumentIR
│       │   │   ├── base.py       #     IRBuilder 抽象基类
│       │   │   └── html.py       #     HTMLBuilder
│       │   ├── transforms/       #   中端: DocumentIR → DocumentIR
│       │   │   ├── base.py       #     IRPass / PassPipeline
│       │   │   ├── numbering.py  #     图表/公式编号
│       │   │   ├── anchor.py     #     锚点生成
│       │   │   ├── section_filter.py  # 章节过滤
│       │   │   └── figure_reorder.py  # 图片重排
│       │   └── emitters/         #   后端: DocumentIR → 目标格式
│       │       ├── base.py       #     IREmitter 抽象基类
│       │       └── markdown.py   #     MarkdownEmitter
│       └── utils/
│           └── logging_config.py
├── tests/
│   └── ir/                       # IR 系统测试 (118 tests)
├── pyproject.toml
└── README.md
```

## 主要模块

### `ir/` — IR 中间表示系统

采用三段式编译器架构，将论文解析为结构化数据，支持变换与多格式导出：

| 层 | 角色 | 核心类 |
|----|------|--------|
| Builder (前端) | 原始格式 → `DocumentIR` | `HTMLBuilder` |
| Transform (中端) | `DocumentIR` → `DocumentIR` | `IRPass`, `PassPipeline` |
| Emitter (后端) | `DocumentIR` → 目标格式 | `MarkdownEmitter` |

**数据模型**: 9 种 Inline 节点 (Text, Emphasis, Link, Math, ImageRef, Superscript, Subscript, Break, RawInline) + 11 种 Block 节点 (Paragraph, Heading, Figure, Table, List, Code, Equation, BlockQuote, Algorithm, Rule, RawBlock)，全部通过 Pydantic discriminated union 自动分发。

**Visitor**: `walk(doc, visitor)` 深度优先遍历 IR 树，内置 `NodeCounter`、`TextCollector`。

### `latex/tex_source.py`

下载和提取 arXiv TeX Source：
- 下载 TeX Source 压缩包
- 解压并提取图片文件
- 解析 LaTeX 文件中的图片引用（展开 `\input`/`\include`；**不计入** `\icmltitle{…}` / `\title{…}` / `\affiliation{…}` 内的 `\includegraphics`，以便与 ar5iv 正文插图顺序一致）
- 建立图片映射关系

### `latex/includes.py`

递归展开 `\input` / `\include` / `\lstinputlisting`，把多文件 TeX 工程合并为单一字符串交给 pandoc。处理循环引用、缺失文件、孤立 `\end{...}`。

### `images/processor.py`

异步图片处理（唯一入口 `process_images_async`）：
- 将 PDF/EPS 图片转换为 PNG（CPU 密集型任务放入 `ProcessPoolExecutor`，`finally` shutdown）
- 复制其他格式的图片（信号量限流）
- 生成图片映射表（figure_index -> local_path）及 **stem → 路径** 映射，供 HTML `<img src>` 解析

### `ir/builders/{html,latex}.py`

前端：原始格式 → `DocumentIR`。
- `HTMLBuilder` 消费 `ParsedArxivHtml`（ar5iv/arXiv HTML）。
- `LaTeXBuilder` 调 pypandoc 转 Pandoc AST 再映射到 IR。
- 封装全部 BS4 / Pandoc 细节，IR 层不接触原始格式。

### `ir/transforms/pipeline.py`

中端：`build_default_pipeline(parser=…)` 是**唯一**管线来源。顺序敏感：
`[SectionFilter?] → Numbering → [SectionNumbering 仅 latex] → FigureReorder → Anchor`。
`NumberingPass` 是编号的**单一来源**：builder 只保留 caption 提取的 id，pass 统一分配自动编号
（跳过 caption 已占用号）、保证 anchor 全局唯一（重复 caption id 去重为 `figure-1-2` 等），
并按 label（arXiv 元素 id）重定向图内链到真实 anchor。

### `ir/emitters/{markdown,json}.py`

后端：`DocumentIR` → 目标格式。
- `MarkdownEmitter`：GitHub-flavored Markdown（接 `linked_citations` / `remove_inline_citations`），链接/图片语法转义、表格单元格 `<br>`、上下标 `<sup>`/`<sub>`，未知类型 `raise EmitterError`。
- `JsonEmitter`：`paper.{meta,document,assets,bib,graph}.json`，`SCHEMA_VERSION` 单一源。


## 测试

运行测试：

```bash
# 全部测试
pytest tests/

# 仅 IR 系统测试 (118 tests)
pytest tests/ir/
```

可选：仅运行性能基准（需安装 `pytest-benchmark`，已包含在 `dev` 额外依赖中）：

```bash
pytest tests/benchmarks/ --benchmark-only
```

**说明**：集成测试里若未关闭 `use_cache`，可能命中 `~/.cache/arxiv2md-beta` 下已有缓存，从而绕过 `respx` 的 HTTP mock；仓库内相关用例已对 `fetch_arxiv_html` 使用 `use_cache=False`。

## 配置

运行时参数由打包的 `arxiv2md_beta/config/default_config.yml` 提供默认值，可按下面顺序覆盖（后者优先）：

1. 默认 `default_config.yml`
2. `environments/<name>.yml`（由 `app.environment` 或 `ARXIV2MD_BETA_APP__ENVIRONMENT` 选择，默认 `development`）
3. 用户 YAML：`--config /path/to.yml` 或环境变量 `ARXIV2MD_BETA_CONFIG_PATH`
4. 嵌套环境变量：前缀 `ARXIV2MD_BETA_`，子节用 `__` 连接（如 `ARXIV2MD_BETA_CACHE__DIR`、`ARXIV2MD_BETA_HTTP__FETCH_TIMEOUT_S`）；环境变量会覆盖 YAML
5. 命令行：`--config`、`--env` 等与 CLI 相关的覆盖（见 `arxiv2md_beta.cli.app` 中 Typer callback）

**不再支持**旧版扁平环境变量名（如 `ARXIV2MD_BETA_CACHE_PATH`、`ARXIV2MD_BETA_FETCH_TIMEOUT_S`）；请改用上述嵌套形式或 YAML。

用户配置目录默认在 `paths.user_config_dir`（见默认 YAML），日志等相对路径会解析到该目录下。

## 依赖

- `beautifulsoup4`: HTML 解析
- `httpx`: HTTP 客户端
- `loguru`: 日志记录
- `pydantic`: 配置模型与校验（环境变量在 loader 中合并）
- `rich`: 终端进度条与批量结果表格
- `tiktoken`: Token 计数
- `Pillow`: 图片处理
- `pdf2image`: PDF 转 PNG
- `aiofiles`: 异步文件 I/O
- `typer`: 命令行子命令与帮助
- `pypandoc` (可选): LaTeX 解析

## 注意事项

1. **PDF 转 PNG**：需要安装 `poppler-utils`（Ubuntu/Debian: `sudo apt-get install poppler-utils`）
2. **LaTeX 解析**：需要系统安装 Pandoc 或使用 `pypandoc_binary`
3. **网络访问**：需要能够访问 arXiv.org
4. **缓存**：默认在 `~/.cache/arxiv2md-beta`（与当前工作目录无关）；相对路径配置会解析到 `$XDG_CACHE_HOME/arxiv2md-beta/` 下。路径与 TTL 见 `cache` 节或 `ARXIV2MD_BETA_CACHE__*` 环境变量
5. **作者单位（TeX）**：默认尝试从已下载的 TeX 解析并合并到元数据；可在配置中关闭 `ingestion.enrich_affiliations_from_tex`
6. **`paper.yml` 增量更新**：再次运行同一输出目录时，磁盘上已有文件中仅存在于用户侧的字段会保留（与 API 新结果深度合并）

## 更新日志

版本与破坏性变更说明见 [CHANGELOG.md](CHANGELOG.md)。

## 许可证

本项目采用 [MIT License](LICENSE) 开源协议。参照 arxiv2md 项目的代码和结构，作为独立项目开发。

## 贡献者与致谢

欢迎提交 Issue 和 Pull Request！

### Contributors

- **Hou Huawei** — 项目创建者与主要维护者
- **Kimi (kimi-k2.7 via kimi-code)** — 共同开发者，参与架构重构、性能优化、CI/CD 建设、静态检查修复与文档更新
- **GLM (GLM-5.3 via ZCode)** — 共同开发者，参与 0.14.0 全项目架构评审与重构（配置合并链修复、收尾代码收敛、网络重试统一、依赖倒置消除与边界 bug 修复）及 0.15.0 图片链路正确性 / 编号单一事实来源重构

> 本项目的多个版本由 Kimi (kimi-k2.7 via kimi-code) 与 GLM (GLM-5.3 via ZCode) 协助完成系统性重构与工程化改进。
