# 元数据与数据源参考

arxiv2md-beta 的元数据从多个来源合并而来。本文说明每个来源提供什么、代码覆盖了哪些字段、以及元数据最终落盘的两种格式（`paper.yml` schema v2 与 `paper.md` YAML front matter）。

## 数据源总览

| 来源 | 触发条件 | 提供内容 | 代码入口 |
|---|---|---|---|
| arXiv API（Atom） | 远程路径，`ingestion.fetch_arxiv_metadata` 开启 | 标题 / 作者 / 日期 / 分类 / DOI / 评论等 | `network/arxiv_api.py` |
| ar5iv / arXiv HTML | 远程 HTML 路径 | 正文、摘要、作者-单位（5 种抽取策略） | `html/parser.py`、`html/authors.py` |
| arXiv abs 页 | 元数据富化阶段 | 作者提示（补充 API 缺失的单位） | `network/arxiv_abs_html.py` |
| OpenAlex | 有作者缺失单位时按 ORCID/姓名补全 | 机构名 | `network/openalex_api.py` + `network/author_enrichment.py` |
| TeX 源 | LaTeX 路径 / 图片管线下载了 TeX 时 | 作者-单位（`\affiliation` 等，排除标题内 logo） | `latex/author_affiliations.py`（`ingestion.enrich_affiliations_from_tex` 可关） |
| Crossref | 有非 arXiv DOI 时 | 期刊 / 卷期页 / 出版商 / 基金 / 许可 / ORCID / ISBN/ISSN | `network/crossref_api.py` |

## arXiv API（Atom）单条 entry 可拿到的字段

依据 [arXiv API User's Manual](https://info.arxiv.org/help/api/user-manual.html)：

| 字段 | 说明 |
|---|---|
| `title` | 标题 |
| `id` | 摘要页 URL（可推出 arXiv ID） |
| `published` | **v1** 首次提交并处理的时间 |
| `updated` | **当前检索版本**的处理时间（多版本时 ≠ `published`） |
| `summary` | 摘要 |
| `author` / `name` | 作者（含 `arxiv:affiliation`，若有） |
| `category`（可多枚） | `term` + `scheme`（arXiv / ACM / MSC 等） |
| `arxiv:primary_category` | 主分类 |
| `link` | `alternate`→摘要页；`related`+`pdf`→PDF；`related`+`doi`→DOI |
| `arxiv:comment` | 作者备注（页数、图数等） |
| `arxiv:journal_ref` | 期刊/会议引用信息（作者填写才有） |
| `arxiv:doi` | DOI（若有） |

注意：

- **没有**引用数、下载量、全文等——那些要换数据源（Crossref / OpenAlex / Semantic Scholar），不是这条 API 的职责。大批量同步官方推荐 OAI-PMH。
- 用法约束：重复查询做缓存、控制频率（官方建议连续调用间隔约 3 秒；批量搜索可设 `ARXIV2MD_BETA_HTTP__MAX_REQUESTS_PER_SECOND=0.33`）。
- 代码已覆盖上表主要字段；`published` 与 `updated` 的语义区分已落地为 `paper.yml` 的 `publication.updated_date`（与首版日期相同则省略）。顶多还能细化每个 `category` 的 `scheme`，属小幅扩展。

## 元数据合并流程（远程 HTML 路径）

```
arXiv API 元数据 ──┐
ar5iv HTML 作者/单位 ─┼→ enrich_metadata → PaperMetadata / paper.yml
abs 页作者提示 ──────┤
OpenAlex 机构补全 ───┘
TeX 作者-单位（已下载 TeX 时合并，ingestion.enrich_affiliations_from_tex 可关）
Crossref DOI 富化（有非 arXiv DOI 时；期刊/卷期页/基金/许可）
```

### Crossref 缓存语义（`network/crossref_api.py`）

- 磁盘缓存于 `<cache.dir>/crossref/<sha256(doi)>.json`，TTL = `cache.ttl_seconds`（默认 86400s；≤0 禁用）。批量处理引用同一 DOI 的论文只抓一次。
- **正负双缓存**：命中缓存 metadata；Crossref 确认 404 也缓存（`metadata: null`），TTL 内不再请求该 DOI。
- 重试耗尽 / 网络故障**不缓存**——下次运行可重试，不会把瞬时故障固化成 TTL 级的"DOI 不存在"。
- arXiv DOI（`10.48550/arXiv.*`，前缀匹配）直接跳过 Crossref。
- `--no-cache` 跳过读写。

## paper.yml（schema v2）

每篇论文目录内的元数据文件，`paper.schema: 2`：

```yaml
paper:
  schema: 2
identifiers:
  arxiv: "2501.14622"
  doi: "10.48550/arXiv.2501.14622"   # 缺失时按 arXiv ID 派生
title: "…"
authors: […]
publication:
  date_published: "2025-01-…"        # v1 提交日（Atom published）
  updated_date: "…"                  # 当前版本日期，与首版相同则省略
classification:
  categories: […]
  primary_category: "…"
content: {…}                          # 摘要、token/字节统计等
urls: {…}
```

v2 相对 v1 的变化：

- 分类独立成 `paper.classification`，不再混入 `content.keywords` 或 `relations`；
- 删除冗余 `paper.id`、截断的 `content.citation`、内嵌 `paper.bibtex`；
- bibtex 改写到同目录 `paper.bib`（用户手改条目在更新时优先保留）；
- 新增 `identifiers.doi` 与可选 `content.license`；
- `publication.updated_date` 区分首版与当前版日期。

**迁移**：存量 v1 用 `arxiv2md-beta paper-yml --migrate PATH` 离线升级（幂等，留 `.bak`）；`convert` 重跑与 `paper-yml --update` 随写盘自动迁移。再次运行同一输出目录时，磁盘上仅存在于用户侧的字段会保留（与 API 新结果深度合并）。

## paper.md YAML front matter

`paper.md` 默认以扁平 YAML front matter 开头（title / arxiv / doi / authors / publication / meta_status / workflow / urls / categories / sections，数据与 paper.yml 同源派生）。关闭方式：`--no-front-matter` 或 `output.md_front_matter: false`。CLI stdout 的摘要保持人类可读格式不变。

## bibtex 子命令

```bash
arxiv2md-beta bibtex <arxiv-id|url|本地 HTML/Markdown 路径> -o refs.bib
arxiv2md-beta bibtex <input> --no-resolve    # 跳过 Crossref DOI 富化
```

从参考文献节抽取条目导出 BibTeX；`--resolve`（默认开）对 DOI 走 Crossref 补全（含上述磁盘缓存）。这是 `citations/` 包的专用旁路，**不接入 convert 主流程**。
