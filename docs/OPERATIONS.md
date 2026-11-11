# OPERATIONS.md — arxiv2md-beta 运维手册

部署、升级、环境排障的实操手册。开发指南见 `AGENTS.md`，用户用法见 `README.md`。

## 安装形态盘点

本机存在两套并行环境，改完代码后两边都要确认：

| 形态 | 入口 | 环境 | 依赖来源 |
|---|---|---|---|
| 开发环境 | `uv run arxiv2md-beta`（仓库内） | 仓库 `.venv` | `uv sync [--extra browser]` |
| **用户级安装** | `~/.local/bin/arxiv2md-beta`（任意 cwd 可用） | `~/.local/share/uv/tools/arxiv2md-beta/` | **editable 指向仓库 `src/`** |

关键点：用户级安装是 **editable**（`__editable__.pth` → 仓库 `src`），代码改动即时生效——但 **依赖不会**。给项目新增可选依赖后，用户级环境不会自动获得，必须重装（见下）。

## 经验教训（2026-11-09 知乎专栏支持上线时）

### 1. uv tool install 不支持 `--extra`，用 `--with`

```bash
# ✗ 报错：Usage error（该 uv 版本的 tool install 无 --extra 旗标）
uv tool install --force --editable --extra browser <repo>

# ✓ 正确
uv tool install --force --editable --with playwright <repo>
```

### 2. `--force` 重装会清掉之前 `--with` 的包

`uv tool install --force --with playwright <repo>` 的输出里出现 `- pypandoc / - texsoup` 时，说明上次安装的 `--with` 包被静默移除（`--parser latex` 模式会随之失效）。**每次重装必须带完整 `--with` 清单**，当前的标准命令：

```bash
uv tool install --force --editable \
  --with playwright --with pypandoc --with TexSoup \
  /home/hhw/workspace/60_Scripts/academic/arxiv2md-beta
```

### 3. playwright 的浏览器二进制：系统 Chrome 即可，无需 `playwright install chromium`

渲染走 `channel="chrome"`（优先系统 `/usr/bin/google-chrome`），不存在时才回退 bundled Chromium（那才需要 `playwright install chromium`）。本机有系统 Chrome，装完 playwright 依赖即可直接用。

### 4. 知乎 `zse-ck` 反爬：纯 HTTP 必 403，工具自动降级浏览器渲染

知乎对 httpx/裸 curl 一律返回 403 + JS 挑战页（API 端点同样封锁）。工具行为：先试一次普通抓取 → 404 判死；拿不到正文则自动降级 Playwright 无头渲染。若见到 `NetworkError: … needs a JS-challenge-capable browser fetch`，即当前运行环境缺 playwright——按教训 1/2 重装，不要怀疑网络。

### 5. 排障入口

- 运行日志：`~/.cache/arxiv2md-beta/logs/<日期>/…-convert-<id>.log`
- 冒烟验证（转换知乎专栏文，5s 级、16 图 + 34 公式，覆盖挑战页渲染/公式还原/图片本地化全链路）：

```bash
cd /tmp && arxiv2md-beta convert "https://zhuanlan.zhihu.com/p/2065227313973825752"
# 期望 exit 0，产出 <标题>/index.md + images/
```

注意：自动化沙箱里 `cd /tmp` 会落到 systemd-private 目录导致写 `'.arxiv2md-paper'` 权限错误——那是沙箱假象，换真实目录重试。

## 例行升级流程

仓库改动后（尤其动了依赖）：

```bash
# 1. 开发环境
cd /home/hhw/workspace/60_Scripts/academic/arxiv2md-beta
uv sync --extra browser --extra latex && uv run pytest tests/ -q

# 2. 用户级安装（教训 2：--with 清单要全）
uv tool install --force --editable --with playwright --with pypandoc --with TexSoup \
  /home/hhw/workspace/60_Scripts/academic/arxiv2md-beta

# 3. 冒烟验证（上面第 5 条的命令）
```

## 版本号

uv_build 迁移后版本单源在 `pyproject.toml` 的 `[project] version`（uv_build 不支持 dynamic version）；`arxiv2md_beta.__version__` 运行时经 importlib.metadata 解析，无需手改。发版流程：改 pyproject version → `uv sync`（刷新 editable dist 元数据）→ 按「例行升级流程」重装用户级环境。守护测试 `tests/test_p0_fixes.py::test_version_single_sourced` 会在漏跑 `uv sync` 时报警。
