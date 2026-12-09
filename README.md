# arxiv2md-beta

将 arXiv 论文转换为 Markdown 的 Python 工具：支持 HTML 与 LaTeX 两种解析模式、图片下载与插入、结构化 JSON 导出，以及微信公众号 / 知乎专栏 / 通用博客页等 Web 文章抓取。

## 功能特性

- **IR 中间表示系统**：三段式编译器架构（四条论文输入路径共用）
  - **前端 (Builder)**：HTML / LaTeX → `DocumentIR`（保底 RawBlock 保留原始格式）
  - **中端 (Transform)**：`build_default_pipeline` 组合的 Pass 管线（章节编号/过滤、编号+锚点、图片重排）
  - **后端 (Emitter)**：`DocumentIR` → Markdown / JSON / 纯文本
- **多源输入**：
  - arXiv 论文（ID 或 URL），HTML（默认，ar5iv/arXiv HTML）或 LaTeX（TeX 源 + pandoc）两种模式
  - 本地 HTML 文件（Science.org、IEEE、ACM 等保存的论文）
  - 本地 arXiv 归档（tar.gz，自动探测 TeX/HTML）
  - **Web 文章**（任意非 arXiv `http(s)` URL，URL 判别路由，博客风格输出 `<slug>/index.md` + `images/`）：
    - 微信公众号文章：`#js_content` 抽取、`data-src` 懒加载修复、图片本地化（空 Referer 绕防盗链）
    - 知乎专栏：公式还原、重定向链接解码；403 反爬自动降级 Playwright 无头渲染（`browser` extra）
    - 通用博客页：trafilatura 主内容抽取，空结果降级 markdownify 整页（表格保留原始 HTML）
- **图片支持**：自动下载 arXiv TeX Source，提取 PNG/JPG/PDF/EPS，PDF/EPS 自动转 PNG（进程池），TikZ 片段可编译为 PNG（上限 `images.tikz_snippet_cap`）；插图与 TeX `\includegraphics` 对齐时排除标题/机构区 logo，避免与正文序号错位
- **结构化导出**：`--structured-output` 导出带 `schema_version`（`2.0`）的 `paper.{meta,document,assets,graph}.json`，Pydantic v2 discriminated union，JSON 往返无损
- **工程化**：uv 管理（`uv.lock` + `uv_build`）、loguru 日志（按次落盘）、Rich 进度与批量汇总、ruff + mypy + gitleaks 提交门禁、黄金快照回归测试

## 安装

项目完全使用 [uv](https://docs.astral.sh/uv/) 管理：

```bash
uv sync                        # 基本依赖 + dev 工具链（默认装 dev group）
uv sync --extra browser        # 另装 Playwright（知乎专栏等 JS 挑战站点）
```

运行：

```bash
uv run arxiv2md-beta --version
```

### 可选依赖

| extra / 系统 | 用途 | 说明 |
|---|---|---|
| `uv sync --extra latex` | LaTeX 解析模式 | 需系统 Pandoc（`sudo apt-get install pandoc`），或改用 `pypandoc_binary`（自带 Pandoc） |
| `uv sync --extra browser` | 知乎专栏等 JS 挑战站点 | Playwright；有系统 Google Chrome 时无需 `playwright install chromium`（走 `channel="chrome"`） |
| `poppler-utils` | PDF 转 PNG | `sudo apt-get install poppler-utils` |

**用户级工具安装**（`uv tool install` 不支持 `--extra`，必须用完整 `--with` 清单）：见 [`docs/OPERATIONS.md`](docs/OPERATIONS.md)。

### 开发者：启用本地提交门禁

hooksPath 不随仓库分发，新 clone 默认静默无门禁，克隆后执行一次：

```bash
git config core.hooksPath .githooks
```

启用后每次提交都会运行 gitleaks、ruff、mypy。

## 使用方法

子命令：**`convert`**（转换，含 Web 文章）、**`batch`**（批量）、**`images`**（仅拉图片）、**`search`**（arXiv 检索）、**`paper-yml`**（元数据生成/更新/迁移）、**`bibtex`**（参考文献导出）、**`config`**（show / validate / init）。

### 基本用法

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

# Web 文章（URL 判别路由，输出 <slug>/index.md + images/）
arxiv2md-beta convert "https://mp.weixin.qq.com/s/…" -o ./blogs
arxiv2md-beta convert "https://zhuanlan.zhihu.com/p/…" -o ./blogs   # 需 browser extra
arxiv2md-beta convert "https://people.idsia.ch/~juergen/….html" -o ./blogs

# 批量：ids.txt 每行一个 ID/URL/本地路径（# 开头与空行忽略；行尾 ` # 注释` 会被剥离，URL 片段 `#` 不受影响）
arxiv2md-beta batch ids.txt -o ./out --no-images --max-concurrency 2

# 仅提取图片到目录（无 Markdown）
arxiv2md-beta images 2501.11120 -o ./img_test

# 转换前核对 arXiv ID（不要凭记忆写 ID）
arxiv2md-beta search "fourier neural operator" --field ti --max-results 5

# 元数据：生成 / 原位更新 / v1→v2 迁移
arxiv2md-beta paper-yml 2501.11120 -o ./out
arxiv2md-beta paper-yml --update ./out/…/paper.yml
arxiv2md-beta paper-yml --migrate ./out/…/paper.yml

# 参考文献导出 BibTeX（默认经 Crossref 富化）
arxiv2md-beta bibtex 2501.11120 -o refs.bib
```

**迁移说明**：旧版省略子命令的写法（如 `arxiv2md-beta 2501.11120`）已改为必须写 `convert`（或其它子命令）。

### 命令行参数（`convert`）

全局选项（写在子命令前）：`--config`、`--env` / `-E`、`--verbose` / `-v`（输出 DEBUG 日志）、`--force-reload`。

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `INPUT` | arXiv ID、URL、本地归档路径、本地 HTML 文件或 Web 文章 URL | - |
| `--parser` | 解析模式：`html` 或 `latex` | 配置中 `cli_defaults.parser` |
| `--html-incomplete` | 检测到 HTML 渲染不完整时的策略：`warn`（日志 + Summary 提示改用 `--parser latex`）、`fallback`（自动改用 TeX 源重转）、`ignore`（静默）；仅 HTML 模式 | 配置中 `cli_defaults.incomplete_html`（`warn`） |
| `--output`, `-o` | 输出根目录 | 配置中 `cli_defaults.output_dir` |
| `--no-images` | 不下载/插入图片（仅 HTML 模式） | False |
| `--remove-refs` | 移除参考文献 | False |
| `--remove-inline-citations` | 移除内联引用 | False |
| `--section-filter-mode` | 过滤模式：`include` 或 `exclude` | `exclude` |
| `--sections` | 逗号分隔的 section 过滤 | - |
| `--section` | 可重复的 section 标题 | - |
| `--include-tree` | 输出 section 树 | False |
| `--emit-result-json` | 打印一行 `ARXIV2MD_RESULT_JSON=...`（含 `paper_output_dir`） | False |
| `--structured-output` | 结构化 JSON：`none` \| `meta` \| `document` \| `full` \| `all`（schema v2.0，全类型 IR 块结构） | `none` |
| `--emit-graph-csv` | 与 `all` 联用，额外输出 `paper.graph.nodes.csv` / `paper.graph.edges.csv` | False |
| `--download-pdf` / `--skip-pdf-download` | 是否在输出目录下载 arXiv PDF | True |
| `--include-anchors` / `--no-include-anchors` | 输出 `<a id="...">` 锚点（仅显式传参时覆盖 YAML/env 配置） | 配置中 `output.include_anchors` |
| `--linked-citations` / `--no-linked-citations` | 内联引用渲染为 `[N](#ref-N)` 链接 | 配置中 `output.linked_citations` |
| `--naming-scheme` | 输出命名方案：`arxiv-ym` / `paper-pipeline` / `classic` | 配置中 `output_naming.naming_scheme` |
| `--force`, `-f` | 忽略幂等检查，强制重新转换 | 关闭 |
| `--allow-stub` | 内容低于 stub 阈值时仍写出（默认报错，退出码 5） | 关闭 |

### 命令行参数（`batch`）

与 `convert` 使用相同的解析与输出相关选项（`--parser`、`--output`、`--no-images`、`--structured-output`、`--force`、`--allow-stub` 等）。额外参数：

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `INPUT_FILE` | 每行一个 INPUT（与 `convert` 的 INPUT 相同）；`#` 开头视为注释 | - |
| `--max-concurrency`, `-j` | 最大并发转换数 | `3` |
| `--delay-seconds` | 从第二条任务起，每条任务开始前休眠的秒数（礼貌限流） | `0` |
| `--fail-fast` | 遇到首个错误即停止；默认处理完所有行并汇总 | 关闭 |

结束时打印 Rich 汇总表（status：`ok` / `error` / `skip-done` 已完成跳过 / `duplicate` 重复行去重 / `pdf-fallback`）；重复 ID 只转换一次。任一项失败则进程退出码为 `1`。请合理设置并发，避免对 arXiv 造成过大压力。

### `search` 子命令

查询默认加引号按短语匹配（`--field` 选 `ti`/`all`/`abs`）；已含 arXiv 字段语法（如 `ti:"..." AND cat:cs.LG`）的查询原样透传。`--json` 输出纯 JSON（便于脚本管道）。批量搜索建议设置限速 `ARXIV2MD_BETA_HTTP__MAX_REQUESTS_PER_SECOND=0.33`。

## 输出说明

### 输出目录命名（`--naming-scheme`）

| 方案 | 格式 |
|---|---|
| `arxiv-ym`（默认） | `[YYYYMM]-[Source]-[Short]-[Paper Name]/`（如 `202501-Arxiv-Dreamer3-…`） |
| `paper-pipeline` | `[Source]-[Date]-[Short]-[Paper Name]/`（完整 YYYYMMDD） |
| `classic` | `[Date]-[Source]-[Short]-[Paper Name]/`（完整 YYYYMMDD） |

### 每篇论文目录内的产物

| 文件 | 说明 |
|---|---|
| `paper.md`（按命名方案命名） | 正文 Markdown；默认带扁平 YAML front matter（`output.md_front_matter` 可关） |
| `References.md` / `Appendix.md`（其它命名方案为 `<stem>-References.md` / `<stem>-Appendix.md`） | 参考文献与附录 sidecar（存在时拆分；锚点链接指向对应文件） |
| `images/` | 本地化图片 |
| `paper.pdf` / `<目录名>.pdf` | arXiv PDF（`paper-pipeline` 内部方案为 `<目录名>.pdf`；`--skip-pdf-download` 关闭） |
| `paper.yml` | 论文元数据（schema v2，见 [`docs/metadata.md`](docs/metadata.md)） |
| `paper.bib` | BibTeX 条目（用户手改在更新时保留） |
| `paper.manifest.json` | 自描述 manifest：arXiv ID、标题、来源 URL、PDF 路径、字数/字节/token、耗时、状态（`ok` / `pdf_only` / `allowed_stub` / `pdf_fallback`）、`degraded` 与 `warnings`（结构体检发现）、工具版本 |
| `paper.meta.json` 等 | `--structured-output` 导出的结构化 JSON（见下） |

batch 结束后在输出根增量维护 `download_manifest.json`（totals + entries，原子重写）；中断后重跑预填已完成条目并只重试其余。启用结构化导出时输出根还会写 `.arxiv2md-result-<id>.json` 侧车（含 `structured_paths` 路径表）。

### 结构化 JSON（`--structured-output`）

| 文件 | 说明 |
|------|------|
| `paper.meta.json` | arXiv 标识、标题、作者、日期、URL、工具版本、`content_sha256` |
| `paper.document.json` | 章节树 + **全类型 IR 块结构**（paragraph 含 inlines、figure 含 images/caption、table 含 headers/rows、文末 `footnotes` 等） |
| `paper.assets.json` | 图片路径与 TeX stem 映射（`full` / `all`） |
| `paper.graph.json` | 异构图节点/边（`all`；节点类型：paper / section / block / asset） |

```bash
arxiv2md-beta convert 2501.14622 --structured-output all --emit-graph-csv -o ./out
```

## 幂等 / 质量门 / PDF 兜底

- **幂等 / 断点续传**：转换前扫描输出目录下 `.arxiv2md-paper` 标记，同一论文（identity = 含版本号的 arXiv ID）已有完成转换（含非空 Markdown）则跳过；重跑同一 `batch` 清单即断点续传。`--force` 忽略。
- **stub 质量门**：写 `paper.md` 前校验字节数（`output.stub_min_bytes`，默认 5000）与 token 数（`output.stub_min_tokens`，默认 1000），不达标抛 `EmptyContentError`（退出码 5），`--allow-stub` 放行。
- **HTML 渲染不完整检测**：stub 门只查长度，查不出「长但半截」的 HTML（arXiv LaTeXML 遇自定义 `tcolorbox`/`\newtcbox` 宏会在中途停止，正文泄漏原始 TeX 宏）。解析时识别该签名，按 `--html-incomplete` 策略处理：`warn`（默认，日志与 Summary 提示 `arxiv2md-beta convert <id> --parser latex`）、`fallback`（自动改用 TeX 源重转，manifest 记 `parser: latex`）、`ignore`（静默）。退出码不受影响。
- **TeX 失败 PDF 兜底**（`--parser latex`）：TeX 源损坏/缺失时自动下载 arXiv PDF 到输出目录并提示 mineru-parse 命令，退出码 7（`PdfFallbackCompleted`）；不写 Markdown。

### 退出码

`0` 成功 | `1` 未分类失败 | `2` 输入错误 | `3` 下载失败 / ID 不存在 | `4` 解析转换失败 | `5` 空内容（stub）被拒 | `6` 图片处理失败 | `7` PDF 兜底完成（无 Markdown） | `8` 本地存储/缓存失败 | `130` 用户中断

## 配置

运行时参数由打包的 `arxiv2md_beta/config/default_config.yml` 提供默认值，按下面顺序覆盖（后者优先）：

1. 默认 `default_config.yml`
2. `environments/<name>.yml`（由 `app.environment` 或 `ARXIV2MD_BETA_APP__ENVIRONMENT` 选择，默认 `development`）
3. 用户 YAML：`--config /path/to.yml` 或 `ARXIV2MD_BETA_CONFIG_PATH`
4. 嵌套环境变量：前缀 `ARXIV2MD_BETA_`，子节用 `__` 连接（如 `ARXIV2MD_BETA_CACHE__DIR`、`ARXIV2MD_BETA_HTTP__FETCH_TIMEOUT_S`）
5. 命令行覆盖（见 Typer callback 与各子命令选项）

**不再支持**旧版扁平环境变量名（如 `ARXIV2MD_BETA_CACHE_PATH`）；请改用嵌套形式或 YAML。全部配置节及默认值见 `default_config.yml`（app / http / cache / urls / cli_defaults / output_naming / ingestion / parsing / images / logging / features / output），schema 定义在 `config/schema.py`。常用项：

| 用途 | 方式 |
|---|---|
| 缓存目录 / TTL | `ARXIV2MD_BETA_CACHE__DIR` / `CACHE__TTL_SECONDS`（默认 `~/.cache/arxiv2md-beta`，与 cwd 无关；相对路径解析到 `$XDG_CACHE_HOME/arxiv2md-beta/`） |
| HTTP 超时 / 限速 | `ARXIV2MD_BETA_HTTP__FETCH_TIMEOUT_S` / `HTTP__MAX_REQUESTS_PER_SECOND` |
| 日志级别 / 文件 | 默认 INFO；`--verbose` 强制 DEBUG；`ARXIV2MD_BETA_APP__LOG_LEVEL`。每次运行单独落盘 `~/.cache/arxiv2md-beta/logs/YYYY-MM-DD/…-<子命令>-<标签>.log`（`logging.retention_days` 控制保留） |
| 禁用图片 | `--no-images` 或 `ARXIV2MD_BETA_IMAGES__DISABLE` |
| 锚点 / 引用链接 / front matter | `output.include_anchors` / `output.linked_citations` / `output.md_front_matter` |

## Python API

**高级入口**（远程 LaTeX；HTML 用 `IngestionOrchestrator`）：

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

**IR API：手工构建、变换、导出**

```python
from arxiv2md_beta.ir import (
    DocumentIR, PaperMetadata, SectionIR,
    ParagraphIR, TextIR, EmphasisIR, LinkIR, CodeIR,
    HTMLBuilder,                       # 前端
    PassPipeline,                      # 中端
    NumberingPass, SectionNumberingPass, SectionFilterPass, FigureReorderPass,
    MarkdownEmitter,                   # 后端
)
from arxiv2md_beta.ir.transforms import build_default_pipeline

# 1. HTML → DocumentIR
with open("paper.html") as f:
    html = f.read()
doc = HTMLBuilder().build(html, arxiv_id="2501.12345")

# 2a. 变换管线（推荐：唯一管线工厂，与 CLI 内部完全一致）
doc = build_default_pipeline(parser="html").run(doc)

# 2b. 或手工组装（注意顺序敏感：SectionNumbering 仅 latex 且须最先；
#     NumberingPass 已含编号+锚点+链接重定向，无独立 AnchorPass）
doc = PassPipeline().add(NumberingPass()).add(FigureReorderPass()).run(doc)

# 3. DocumentIR → Markdown
md = MarkdownEmitter().emit(doc)
```

**遍历/分析 IR 树：**

```python
from arxiv2md_beta.ir import walk, NodeCounter, IRVisitor

counter = NodeCounter()
walk(doc, counter)
print(counter.counts)  # {"document": 1, "paragraph": 12, "text": 45, ...}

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

**IR 数据模型（Pydantic v2 discriminated union）：**

```python
json_str = doc.model_dump_json(indent=2)
doc2 = DocumentIR.model_validate_json(json_str)

# 9 种 Inline: text, math, image_ref, break, raw_inline, emphasis, link, superscript, subscript
# 11 种 Block: paragraph, heading, blockquote, list, code, rule, equation,
#              figure, table, algorithm, raw_block
# 文档级: SectionIR / PaperMetadata / AuthorIR / FootnoteIR（脚注定义挂在 DocumentIR.footnotes）
```

## 项目结构

分层设计与数据流见 [`docs/architecture.md`](docs/architecture.md)；完整逐文件模块地图见本节末尾。概览：

```
arxiv2md-beta/
├── src/arxiv2md_beta/
│   ├── cli/            # 入口层：Typer CLI（app、options、runner/、search_cmd、config_cmd）
│   ├── ingestion/      # ★ 论文编排：输入语义（query、results）+ orchestrator、latex、local、local_html + build/ + finalize/
│   ├── web/            # ★ Web 文章旁路：微信/知乎/通用博客抽取（ingest、urls、browser、constants）
│   ├── network/        # 取源层：HTTP 客户端、统一重试、下载原语、arXiv/Crossref/OpenAlex API
│   ├── sources/        # ★ 源适配层：html/（ar5iv 解析）、latex/（TeX 工程 + 机构富化）
│   ├── ir/             # ★ IR 三层：builders/ → transforms/ → emitters/ + 数据模型 + visitor + resolvers
│   ├── output/         # ★ 输出层：layout、manifest、quality_gate + markdown/ + metadata/
│   ├── images.py       # 图片下载与处理（process_images_async 唯一入口）
│   ├── citations/      # bibtex 子命令旁路（models、resolver、formatter、html_parser）
│   ├── config/         # 配置：default_config.yml + environments/ + loader + Pydantic schema
│   └── utils/          # 日志、进度、文本处理、原子写等基础工具
├── tests/              # 测试套件（含 IR 单测与黄金快照回归）
├── docs/               # architecture / metadata / OPERATIONS
└── pyproject.toml      # uv_build；版本单源
```

包间依赖沿数据流单向（无环）：`cli → ingestion/web → {network → sources → ir → output}`。

### 完整模块地图（逐文件）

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
│   │   ├── completeness.py #   HTML 静默截断检测 + 产物 Markdown 结构体检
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
│   └── resolvers.py       # ImageResolver：构建期图片路径多策略回退（exact→stem→index→path_map）
│
├── ingestion/             # ★ 论文编排层（四路论文输入统一 (params, query, sections, dir) 签名）
│   ├── __init__.py        # 导出 ingest_paper（= 远程 LaTeX 入口；HTML 用 Orchestrator）
│   ├── query.py           # 输入语义：ArxivQuery / LocalArchiveQuery / LocalHtmlQuery 模型 + parse_arxiv_input 等解析 + collect_sections
│   ├── results.py         # IngestionResult / IngestionMetadata（编排层输出契约）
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
│   ├── urls.py            # Web URL 判别与 WebQuery 解析（wechat / zhihu / webpage）
│   ├── browser.py         # Playwright 无头渲染（channel="chrome"，知乎 403 降级）
│   └── constants.py       # CHROME_USER_AGENT 单一来源
│
├── images.py              # 图片处理：process_images_async（唯一入口）：下载 / PDF→PNG(进程池) / TikZ / EPS（images 子命令流程在 cli/runner/images.py）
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
├── config/                # ★ 配置层：YAML 数据与加载器/schema 同处一包
│   ├── default_config.yml #   打包默认配置（uv_build 自动收进 wheel）
│   ├── environments/      #   环境 profile（development / production / test）
│   ├── loader.py          #   深度合并链（手写 deep_merge，列表替换）+ 环境变量叠加
│   └── schema.py          #   12 个配置 section 的 Pydantic 模型
│
└── utils/                 # 基础工具：logging_config、progress、performance(timed_operation)、
                           # text(姓名匹配/去重/括号配平/citation 姓氏提取)、atomic_io、concurrency、arxiv_ids 等
```

## 测试

```bash
uv run pytest tests/ -q          # 全部测试
uv run pytest tests/ir/          # 仅 IR 系统测试
```

- **黄金快照**：`tests/test_golden_snapshot.py` 固化 builder→pipeline→emitter 全链路输出；有意变更输出时用 `GOLDEN_REGEN=1 uv run pytest tests/test_golden_snapshot.py` 重新生成（regen 路径会跳过并展示 diff，需人工确认后提交）。
- 集成测试若未关 `use_cache` 可能命中 `~/.cache/arxiv2md-beta` 已有缓存从而绕过 `respx` mock；相关用例已对 `fetch_arxiv_html` 使用 `use_cache=False`。

## 注意事项

1. **PDF 转 PNG**：需要 `poppler-utils`
2. **LaTeX 解析**：需要系统 Pandoc 或 `pypandoc_binary`
3. **网络访问**：需要能访问 arxiv.org / ar5iv.labs.arxiv.org（镜像回退 `export.arxiv.org` 可配置）
4. **作者单位（TeX）**：默认尝试从已下载的 TeX 解析并合并到元数据；`ingestion.enrich_affiliations_from_tex` 可关

## 文档地图

| 文档 | 内容 |
|---|---|
| [`AGENTS.md`](AGENTS.md) | AI 协作入口：目录指针、硬性规则与验证命令 |
| [`CONVENTIONS.md`](CONVENTIONS.md) | 规则与不变式的唯一权威源（冲突以它为准） |
| [`docs/architecture.md`](docs/architecture.md) | 架构设计：分层、五条输入路径、IR 三层、异常体系、技术债 |
| [`docs/metadata.md`](docs/metadata.md) | 元数据参考：数据源、合并流程、paper.yml v2、front matter |
| [`docs/OPERATIONS.md`](docs/OPERATIONS.md) | 运维手册：uv tool 用户级安装、例行升级、排障 |
| [`CHANGELOG.md`](CHANGELOG.md) | 版本与破坏性变更 |

## 许可证

本项目采用 [MIT License](LICENSE) 开源协议。参照 arxiv2md 项目的代码和结构，作为独立项目开发。

## 贡献者与致谢

欢迎提交 Issue 和 Pull Request！

### Contributors

- **Hou Huawei** — 项目创建者与主要维护者
- **Kimi (kimi-k2.7 via kimi-code)** — 共同开发者，参与架构重构、性能优化、CI/CD 建设、静态检查修复与文档更新
- **GLM (GLM-5.3 via ZCode)** — 共同开发者，参与 0.14.0 全项目架构评审与重构、0.15.0 图片链路正确性 / 编号单一事实来源重构，以及 0.15.1 四批次代码审计（死代码清理、18 项 bug 修复、去重重构、大文件拆分）

> 本项目的多个版本由 Kimi (kimi-k2.7 via kimi-code) 与 GLM (GLM-5.3 via ZCode) 协助完成系统性重构与工程化改进。
