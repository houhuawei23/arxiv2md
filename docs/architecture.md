# arxiv2md-beta 架构

> 状态反映 2026-12-09 全项目审计（IR 遍历/发射、builder、管线、基础设施、测试与文档）之后的事实核对；更早的包组织重构见 `CHANGELOG.md`。

## 设计主导思想

**一个路由器，源逻辑可插拔；IR 是唯一中间表示；`build_default_pipeline` 是唯一管线来源；Emitter 拥有最终输出；后处理单次单层；Fail Fast；Schema 即契约。**

多条输入路径在「取源 + 建 IR」上各自不同（远程有 API 元数据 + 机构富化，本地没有；Web 文章是完全不同的产物形态），但在「跑 pass → emit → 后处理 → 落盘」上共享同一套尾部。

## 总分层

```
入口                 cli/app.py（命令注册 + 全局错误守卫）
                     cli/runner/{convert,batch,images,paper_yml,bibtex}.py、cli/search_cmd.py、cli/config_cmd.py
   │
路由                 cli/runner/convert.py::run_convert_flow
   │                   5 路分支：本地 HTML / 本地归档 / 远程 LaTeX / 远程 HTML（默认）/ Web 文章
   │                   └─ Web 源 → web/ingest.py（博客风格输出 <slug>/index.md，不经论文 persist 尾部）
   │                 汇聚：cli/output_finalize.py::finalize_convert_output
Ingestion            ingestion/orchestrator.py（远程 HTML，三阶段 run()）
                     ingestion/{latex,local,local_html}.py
                     共享构建 ingestion/build/{builders,files}.py；
                     共享尾 ingestion/finalize/{finalize,persist}.py（emit / 结构化导出 / 质量门 / 命名 / 写盘 / PDF / manifest）
   │
IR 三层              ir/builders → ir/transforms → ir/emitters（ir/{document,blocks,inlines,assets}.py 数据模型）
   │                 ir/transforms/pipeline.py::build_default_pipeline（唯一管线工厂）
   │
源适配               sources/html/（parser,authors,degraded,svg_repair）
                     sources/latex/（tex_source,includes,author_affiliations,enrichment）
   │
取源                 network/（http,retry,download,fetch,arxiv_api,arxiv_search,arxiv_abs_html,
                     crossref_api,openalex_api,author_enrichment,mirror）
   │
输出                 output/{layout,manifest,quality_gate}
                     output/markdown/{postprocess,utils,front_matter}
                     output/metadata/{paper_yml,paper_yml_path}
横切                 images.py、citations/、config/（YAML+loader+schema）、utils/
旁路                 web/（微信/知乎/通用博客，独立于论文 IR 管线）
```

### 包间依赖（实测，无环）

```
cli       → ingestion, web, citations, images, network, output, config, sources, utils, params, exceptions
ingestion → sources, ir, network, output, images, config, utils, contracts, params, exceptions
web       → network, output, utils, params, exceptions
ir        → sources（前端桥，见下）, config, utils, contracts, exceptions
sources   → network, config, utils, contracts, exceptions
output    → config, utils, exceptions
network   → config, utils, exceptions
images    → config, contracts, utils, exceptions
citations → network, utils
utils     → config
config    → exceptions
contracts → （仅父层导入；跨层数据契约 ParsedArxivHtml / TexSourceInfo / HtmlCompletenessIssue）
params    → config, output（CLI 与 ingestion 共享的参数对象）
```

方向即数据流：入口 → 编排 → （取源 → 源适配 → IR → 输出）。新增包间依赖前先对照此图。

## 输入路径（5 条）

`run_convert_flow` 按输入类型路由：

| 输入模式 | 触发条件 | 入口 | Builder |
|---|---|---|---|
| 远程 arXiv HTML | `convert <id\|url>`（默认） | `IngestionOrchestrator.run` | HTMLBuilder |
| 远程 arXiv LaTeX | `--parser latex` | `ingest_paper`（`ingestion/latex.py`） | LaTeXBuilder |
| 本地 HTML 文件 | `convert path.html` | `ingest_local_html` | HTMLBuilder |
| 本地归档 | `convert paper.tar.gz` | `ingest_local_archive`（自动探测 TeX/HTML） | LaTeX 或 HTML Builder |
| Web 文章 | 非 arXiv 的 `http(s)` URL（URL 判别） | `web/ingest.py::ingest_web_article` | 专用抽取器（非 IR） |

- 公共 API `ingestion.ingest_paper()` 现仅是远程 LaTeX 入口；HTML 需用 `IngestionOrchestrator`（`ingestion/__init__.py` 顶部注释即此约定）。
- 四条论文路径共享同一构建/收尾：构建入口 `ingestion/build/builders.py`（`build_html_document` / `build_latex_document`），收尾 `ingestion/finalize/finalize.py`（`finalize_ingestion_output` → `IngestionMetadata`），落盘 `ingestion/finalize/persist.py`。
- **Web 路径不走 IR**：微信公众号 / 知乎专栏 / 通用博客页由独立顶级包 `web/` 直接抽取为 Markdown（trafilatura 主内容抽取，空结果降级 markdownify 整页），输出 `<slug>/index.md` + `images/`，图片全部本地化、链接重写为相对路径。知乎专栏 403 反爬页自动降级 `web/browser.py` 的 Playwright 无头渲染（`channel="chrome"`，优先系统 Chrome）。

## 数据流（论文路径）

```mermaid
flowchart TD
    CLI["CLI convert &lt;id|url|path&gt;"] --> Router["run_convert_flow"]
    Router -->|本地 HTML| LH["ingest_local_html"]
    Router -->|本地归档| LA["ingest_local_archive"]
    Router -->|远程 latex| LL["ingest_paper"]
    Router -->|远程 HTML 默认| ORC["IngestionOrchestrator.run"]

    LH --> Build["Builder.build → DocumentIR"]
    LA --> Build
    LL --> Build
    ORC --> Build

    Build --> Pipe["build_default_pipeline(parser=…)"]
    Pipe --> Emit["emit_split_markdown\n(main/references/appendix + 单次 finalize_markdown)"]
    Emit --> Save["persist_ingestion_output\n(质量门 / 命名 / paper.yml / PDF / manifest)"]
    Emit -.可选.-> Json["run_structured_export → paper.*.json"]
    Save --> Fin["finalize_convert_output\n(写 main.md / sidecars / 结果 JSON 行)"]
    Json --> Fin
```

### 远程 HTML 编排细节（`IngestionOrchestrator.run`）

```
parse_query
  → 并行 fetch HTML + API metadata（HTML 解析 offload 到线程）
  → filter_sections（BS4 层，用于 summary/tree）
  → setup_output_dir
  → fetch TeX source + process_images_async（进程池 PDF→PNG）
  → build_ir (HTMLBuilder)              [to_thread]
  → enrich_metadata（API + abs 页提示 + OpenAlex 机构补全 + TeX 机构合并）[to_thread]
  → run_transforms (build_default_pipeline)          [to_thread]
  → normalize_abstract / strip_abstract_heading     [to_thread]
  → emit_markdown (emit_split_markdown)              [to_thread]
  → build_result
  → save_paper_yml
  → structured_export (run_structured_export)
  → build_metadata
```

CPU 密集步骤经 `asyncio.to_thread` 卸载，batch 模式下事件循环可并发推进其它论文。

## IR 三层（`ir/`）

### 1. Builder（前端，`ir/builders/`）

格式 → `DocumentIR`。封装全部 BS4 / Pandoc 细节，IR 层不接触原始格式（唯一泄漏是保底 `RawBlockIR(format=…)`，按设计保留原始内容不丢失）。Builder 是 `ir/` 中**唯一**允许依赖 `sources/` 的成员（前端桥：compiler 里 parser/lexer 本就属于 front-end）——`transforms` 与 `emitters` 必须保持纯 IR。

- `html.py::HTMLBuilder`：消费 `ParsedArxivHtml`（契约在 `contracts.py`），直接复用解析结果避免二次 BS4 解析。
- `latex.py::LaTeXBuilder`：调 pypandoc 转 Pandoc AST 再映射到 IR。
- 共享纯函数模块（两 builder 复用）：`_algorithm.py`（算法伪代码 keyword/嵌套分组）、`_display_split.py`（段落在 display-math 处拆分）、`_html_extract.py`（math/table/listing 通用抽取）、`_math_norm.py`（math LaTeX 规范化正则）、`_shared.py`（bib-ref 等共享正则）、`_table_spans.py`（表格 span）。
- `ir/resolvers.py::ImageResolver`：构建期的纯路径查找器，多策略回退 exact → stem → index → path_map。

### 2. Transform（中端，`ir/transforms/`）

`build_default_pipeline(parser=…)` 是**唯一**管线来源（四条论文路径全部调它，曾因五处手搓 pipeline 漂移而出此下策）。实际顺序（顺序敏感）：

```
LaTeX:  SectionNumberingPass          # ① 仅 parser="latex"；HTML 是 no-op
        [SectionFilterPass]           # ② --sections 非空时（include/exclude）
        [SectionFilterPass(exclude)]  # ③ --remove-refs（排除 references/bibliography）
HTML/LaTeX 共用:
        NumberingPass                 # ④ 编号 + 锚点 + 链接重定向（单一来源）
        FigureReorderPass             # ⑤ 图移到首次引用处
```

- **① 最先**：`--sections` 可能按 `struct_id`（`sec_2_1`）选择，该 id 由 `SectionNumberingPass` 分配，必须先于过滤存在；被过滤掉的节带着编号前缀一起消失，不会出现在输出里。
- **④ `NumberingPass` 是编号与锚点的单一来源**（已吸收原 `AnchorPass`，`ir/transforms/` 中不再有 anchor.py）：builder 只保留 caption 提取的 id；pass 统一分配自动编号（跳过 caption 已占用号）、保证锚点全局唯一（重复 caption id 去重为 `figure-1-2` 等）、预扫描 builder 已有的 `<a id>` span 锚点防碰撞，并按 label（arXiv 元素 id）与 arXiv section fragment（`S4`、`S4.SS1`）重定向文档内链到真实锚点。
- **⑤ 依赖 ④** 填的 `figure_id`；识别 `Figure 3`、`Figures 3 and 4`、`Fig. 3-7` 及 LaTeX `\ref{label}`（仅 `kind="internal"` 链接，引用/脚注标记不参与）。
- Pass **就地变异** `DocumentIR` 且非纯函数——每文档只跑一次；需要保留变换前文档须先 `copy.deepcopy`。
- 辅助：`_anchors.py`（`slugify` / `unique_slug`）、`section_filter.py::split_ir_sections`（main/references/appendix 三分，供 sidecar 拆分）。

### 3. Emitter（后端，`ir/emitters/`）

- `markdown.py::MarkdownEmitter`：`DocumentIR` → GitHub-flavored Markdown。构造接 `linked_citations` / `remove_inline_citations`；脚注渲染为文末标准 `[^N]:` 定义（`DocumentIR.footnotes`）；链接/图片语法转义、表格单元格 `<br>`、上下标 `<sup>`/`<sub>`；未知 Block/Inline 类型 `raise EmitterError`（不静默丢）。
- `json_emitter.py::JsonEmitter`：`paper.{meta,document,assets,graph}.json`，`SCHEMA_VERSION` 单一源（`json_emitter.py` 模块常量，当前 `"2.0"`）。`paper.bib.json` 已删除（曾恒为空占位；参考文献内容在拆分后的 References Markdown 里）。
- `escapes.py`：Markdown 转义共享。

## IR 数据模型

Pydantic v2 discriminated union（`Annotated[... | Field(discriminator="type")]`），`extra="forbid"`（单点配置 `ir/core.py`）。

| 组 | 成员 |
|---|---|
| `BlockUnion`（11，`ir/blocks.py`） | paragraph, heading, blockquote, list, code, rule, equation, figure, table, algorithm, raw_block |
| `InlineUnion`（9，`ir/inlines.py`） | text, math, image_ref, break, raw_inline, emphasis, link, superscript, subscript |
| `AssetUnion`（2，`ir/assets.py`） | image_asset, svg_asset |
| 文档级（`ir/document.py`） | `DocumentIR`（metadata / abstract / front_matter / sections / assets / **footnotes**）、`SectionIR`（title/level/anchor/struct_id/unnumbered/number_prefix/blocks/children）、`PaperMetadata`、`AuthorIR`、`FootnoteIR`（`[^N]:` 脚注定义，1-based 编号 + 内容块，emitter 渲染为文末定义行） |

- `DocumentIR` JSON 往返无损（`model_dump_json` / `model_validate_json`），所有节点按 `type: Literal[...]` 自动分发。
- `walk()`（`ir/visitor.py`）深度优先遍历，覆盖 abstract / front_matter / sections / assets / metadata.authors / footnotes；`_CHILD_SPECS` 由 `test_child_specs_cover_every_child_field` 守护。内置 `NodeCounter`、`TextCollector`。

## 后处理（单次，emission 层）

`output/markdown/postprocess.py::finalize_markdown` = `format_markdown_output ∘ clean_markdown_output`（锚点换行、表格标题、display-math 简化、bullet 去重、空行压缩、可选剥锚点、数学 LaTeX 清洗、`$` 间距）。由 `emit_split_markdown` 在 emit 后**单次**应用；CLI finalize 层不再做第二遍。

sidecar 拆分（main / references / appendix）由 `split_ir_sections` 在 IR 层完成，references sidecar 清空 abstract 防泄漏；`settings.output.include_anchors` 决定是否剥锚点。

## 网络层

- `network/http.py`：共享 `httpx.AsyncClient` 单例。`get_http_client()` 检测 event loop 变化并重建；`close_http_client()` / `run_async(coro)` 顶层优雅关闭；代理读 `HTTP_PROXY` / `HTTPS_PROXY`。
- `network/retry.py`：**统一重试原语**（audit6 合并了原先五处语义各异的内联循环）。`request_with_retries(url, label, not_found=…)` —— `not_found` 哨兵区分「确认 404」与「重试耗尽」；`strict_http_retry_loop`；`compute_backoff` 指数退避 + 抖动；`retry_status_codes` / `non_retryable_status_codes` 可配置（默认 403/410/451 不重试）。
- `network/download.py`：唯一下载原语。`fetch_text_with_retries` / `download_file_with_retries`（流式 `.part` 缓存写、mtime TTL 缓存）、`with_mirror_fallback`（arXiv 404/限流时回退 `export.arxiv.org`，`http.mirror_on_404` / `mirror_on_rate_limit`）、`raise_for_arxiv_status`。
- `network/crossref_api.py`：DOI 元数据富化，磁盘缓存（`cache.dir/crossref/`，SHA256 键，`cache.ttl_seconds` TTL）。**正负双缓存**：命中缓存 `metadata`；确认 404 也缓存（`metadata: null`，`_CACHED_MISS` 哨兵），TTL 内不再请求；重试耗尽/网络故障**不**缓存（下次可重试）。`is_arxiv_doi` 前缀匹配跳过 arXiv DOI。
- `network/author_enrichment.py` + `openalex_api.py`：OpenAlex 机构补全（ORCID 匹配）+ arXiv abs 页作者提示合并；`arxiv_abs_html.py` 抓 abs 页。
- `network/arxiv_api.py`：Atom API 元数据；`arxiv_search.py`：`search` 子命令的查询 API；`fetch.py`：ar5iv/arXiv HTML 抓取；`mirror.py`：镜像 URL 构造。

## sources/（源适配层）

格式感知解析，产出契约对象（`ParsedArxivHtml` / `TexSourceInfo`，契约在 `contracts.py`），是 `network`（取源）与 `ir/builders`（建 IR）之间的明确一级：

- `sources/html/parser.py`：BeautifulSoup 解析器 → `ParsedArxivHtml`。
- `sources/html/authors.py`：作者-单位抽取，五种策略 + 启发式关键词表。
- `sources/html/degraded.py`：退化 LaTeXML 输出（标题/摘要/label 丢失）的文档根恢复启发式。
- `sources/html/svg_repair.py`：SVG 修复。
- `sources/latex/tex_source.py`：TeX 源下载 / 缓存 / 归档解压（staging swap）。
- `sources/latex/includes.py`：递归展开 `\input` / `\include` / `\lstinputlisting`（循环引用、缺失文件、孤立 `\end{...}` 处理），多文件 TeX 工程合并为单一字符串交 pandoc。
- `sources/latex/author_affiliations.py`：TeX 侧作者-单位解析（含 `\icmltitle` / `\title` / `\affiliation{}` 内 logo 排除，与 ar5iv 插图顺序对齐）。
- `sources/latex/enrichment.py`：TeX 机构富化编排（settings 门 + 下载 + 合并），`convert` 与 `paper-yml` 共用——原在 `output/metadata_tex.py`，因 output 层不应反向依赖源解析而移入此层。

## 异常体系

```
Arxiv2mdError (exit_code 类属性)
├── UserInputError (2)        无效 CLI 输入 / 配置错 / 缺依赖
├── NetworkError (3)          HTTP 失败（含 TexSourceNotFoundError）
│   └── NonRetryableNetworkError   确定性失败（如 404），重试循环立即上抛
├── IngestionError (4)        管道失败（LocalHtmlIngestionError, LocalIngestionError）
├── ParseError (4)            HTML/LaTeX/paper.yml 解析失败（含 ParserNotAvailableError，带 source_snippet）
├── BuilderError (4)          IR builder 失败
├── EmitterError (4)          IR emitter 失败（含未知节点类型）
├── EmptyContentError (5)     stub 质量门拒绝（--allow-stub 放行）
├── ImageProcessingError (6)  图片处理失败（PDFConversionError）
├── PdfFallbackCompleted (7)  TeX 失败 → PDF 兜底完成（部分成功信号，非失败）
└── StorageError (8)          文件/归档失败（ArchiveExtractionError）
```

src 内 0 裸 `raise ValueError/RuntimeError`。`cli/app.py::_handle_command_error` 把 `Arxiv2mdError` 映射到退出码（`KeyboardInterrupt` → 130），其它异常退 1。batch 模式 `except (Arxiv2mdError, OSError)` 收集 per-paper 错误。完整退出码语义见 README「退出码」。

## 配置系统

打包默认 `src/arxiv2md_beta/config/default_config.yml`，schema 在 `config/schema.py`（12 个 section：app / http / cache / urls / cli_defaults / output_naming / ingestion / parsing / images / logging / features / output）。

合并优先级：**命令行 > 环境变量（`ARXIV2MD_BETA_` 前缀、`__` 嵌套）> 用户 YAML（`--config` / `ARXIV2MD_BETA_CONFIG_PATH`）> 环境 profile（`environments/*.yml`，由 `app.environment` 选择）> 默认 YAML**。`config/loader.py` 手写 `deep_merge`（列表替换不合并）。`IngestionOrchestrator.__init__(params, settings=None)` 支持注入。

## 产物健康检查（两层，均非致命）

字节/token 数的 stub 门（`output/quality_gate.py`）只能判断「是不是空/太短」，判断不了「是不是残缺」。两层结构检测把「转换成功但产物退化」变成可告警、可审计的事实：

- **源侧截断**：`sources/html/completeness.py::detect_html_completeness` 在写 Markdown 前识别 LaTeXML 静默截断签名（正文泄漏 `\newtcbox` / `\definecolor` 等原始宏 + 节数异常少）。`--html-incomplete {warn,fallback,ignore}` 决定只告警、自动改用 TeX 源，或忽略。
- **产物侧体检**：`detect_markdown_structure_issues()` 在落盘前扫描最终 Markdown：原始表格单元、缺失本地图片、残留 TeX 宏、压行/粘连标题、破损数学、泄漏的结构化 HTML（`<dl>/<div>/<svg>/...`，有意保留的 grid `<table>/<img>` 除外）。发现走 `IngestionResult.warnings` → 日志 + CLI Summary，并写入 `paper.manifest.json` 的 `warnings` / `degraded`；退出码不变。

## 关键设计约束

- **IR 层不接触格式特定源**：Builder 封装 BS4/Pandoc，Transform 纯 IR，Emitter 走 IR 不回 parse。
- **未知节点类型不静默丢弃**：`MarkdownEmitter` 对未处理类型 `raise EmitterError`（JSON emitter 直接序列化 pydantic 模型）。
- **`build_default_pipeline` 是唯一管线来源**；pass 顺序敏感，见上文各条依赖关系。
- **编号与锚点单一来源**：`NumberingPass`（builder 只保留 caption 提取值）。
- **后处理单次单层**：emission 层 `finalize_markdown`；CLI finalize 不再后处理。
- **命名方案显式传递**：`create_paper_output_dir(..., naming_scheme=...)` 由调用方传入；目录名与文件名共用同一方案，不在两层各自回退 settings。
- **IR 子节点表守卫**：`ir/visitor.py::_CHILD_SPECS` 与 pydantic 字段由 `tests/ir/test_visitor.py` 反射对账；新增可递归字段漏登记即测试失败。
- **锚点闭包守卫**：`tests/ir/test_anchor_closure.py` 断言每个内部链接目标都有对应 `<a id>` 且锚点唯一；同一测试覆盖「锚点被丢弃 / 未去重 / 嵌套容器未重定向」整族问题。
- **参数穿线守卫**：`tests/test_flag_threading.py` 用 AST 断言 `create_paper_output_dir` 的每个调用点都传 `naming_scheme`；新增调用点漏传即失败。
- **LaTeX 掩码单一来源**：verbatim/注释的忽略区间统一由 `utils/latex_mask.py::build_latex_ignored_mask` 提供，include resolver 与 Pandoc builder 不得各写一份。
- **文本读取不丢字符**：TeX 等源文件统一 `utils/text.py::read_text_lossless`（UTF-8 失败退 latin-1），禁止 `errors="ignore"` 静默丢字节。
- **完成哨兵**：`.arxiv2md-complete` 只在全部产物（主文件、sidecar、PDF、manifest）落盘后写入；幂等判定（`find_completed_output_dir` / `CompletedIdentityIndex`）要求 marker 匹配 + 哨兵存在 + 非空 Markdown，崩溃中的目录不会被当成功跳过。
- **HTML golden**：`tests/test_golden_snapshot.py` 同时锁定 LaTeX 与 HTML（默认解析路径）的主文/References 输出；默认路径的行为变化必须显式 regen 并人工看 diff。
- **包间依赖守卫**：`tests/test_architecture_deps.py` 解析真实 import，断言无环、低层不倒置依赖高层。
- **重试语义单一来源**：`network/retry.py`；「确认 404」与「重试耗尽」用哨兵区分，负缓存只吃前者。
- **`SCHEMA_VERSION` 单一源**：`ir/emitters/json_emitter.py` 模块常量（唯一消费者即 emitter 自身）。
- **版本号单一源**：pyproject `version`，运行时 `importlib.metadata` 解析（守护测试 `test_version_single_sourced`）。
- **共享 HTTP client 跨 loop 重建**；batch 并发靠 `asyncio.to_thread` 卸载 + 全局并发上限（`http.max_concurrent_requests`、`images.global_max_concurrency`）。
- **共享常量单一来源**：`web/constants.py::CHROME_USER_AGENT`（web 抓取 UA，唯二消费者是 `web/ingest.py` 与 `web/browser.py`），图片复制统一走 `ingestion/build/files.py`。
- **包间依赖单向无环**：见「总分层」的实测依赖图；`ir/` 中只有 `builders/` 允许依赖 `sources/`（前端桥），`network` 不依赖 `citations`（姓氏/key 工具下沉 `utils/text.py`），`output` 不依赖 `sources`。

## 已知技术债

- `ir/builders/latex.py` 若干处 mypy 宽松（pandoc AST `Any`，需 TypedDict 化）。
- `_SETTINGS` 全局被 network/images 等 lookup（功能正确；全量 DI 需改大量签名 + 测试夹具，评估后故意保留）。
- 评估过、**故意不做**的项（低收益/高风险，勿轻易重开）：orchestrator 构造注入 vs contextvar 的双通道配置；脚注定义就近放置（caption 内）；emitter 对代码块尾部空白的行为改动。

### 待办（2026-12-09 第二轮审计中已确认、尚未修复）

按来源分列，严重度自评；修复时优先补对应守卫测试。

- **CLI / 落盘**：`--linked-citations` 在默认 `include_anchors=false` 下是 no-op；目录名碰撞后缀可能超过 NAME_MAX；persist 的 tiktoken/结构体检/JSON 写盘仍在事件循环上。
- **Web**：页面与图片响应仍是全量缓冲（图片已限 64 MiB，页面未限流式上限）；图片 URL 可指向任意主机（未限制私有网段，CLI 场景风险较低）。
- **Builders**：HTML list item 中的 `span.ltx_p` 被拆成多个段落；HTML 脚注内的块级子内容退化为 raw inline；HTML figure 的 caption fallback 仍可能取到嵌套面板题注；`_consumed_svg_ids` 存 `id()` 整数，理论上可被回收复用；`_meta_to_text` 对未处理的 MetaValue 输出 Python repr。
- **Sources / Network**：元数据超时会丢弃已取得的 Atom 元数据；`svg_repair` 基于正则、单个畸形 `<svg>` 会让后续修复全部停止；HTML completeness 检测存在误报（正文讨论宏）与漏报（宏在 `<pre>` 内）。
- **测试**：web 抽取没有 golden 快照；`ingestion/local.py`、`ingestion/local_html.py`、`images.process_images_async`、`web/browser.py` 覆盖率低；`tests/benchmarks` 默认不跑。
