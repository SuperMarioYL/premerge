[English](./README.en.md) | **简体中文**

<p align="center">
  <picture>
    <source media="(max-width: 600px) and (prefers-reduced-motion: reduce)" srcset="./assets/hero-mobile-static.svg">
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/hero-mobile-dark.svg">
    <source media="(max-width: 600px)" srcset="./assets/hero-mobile-light.svg">
    <source media="(prefers-reduced-motion: reduce)" srcset="./assets/hero-static.svg">
    <source media="(prefers-color-scheme: dark)" srcset="./assets/hero-dark.svg">
    <img src="./assets/hero-light.svg" width="1200" alt="两个 agent 分支在同一个测试定义上相撞，premerge gate 在记录 keep / merge / drop 决定前以 1 退出">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/SuperMarioYL/premerge/releases"><img alt="version 0.2.0" src="https://img.shields.io/badge/version-0.2.0-2f8f78?style=flat-square"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776ab?style=flat-square&logo=python&logoColor=white">
  <a href="./LICENSE"><img alt="MIT" src="https://img.shields.io/badge/license-MIT-2f8f78?style=flat-square"></a>
  <a href="./.github/workflows/ci.yml"><img alt="CI: pytest + fixture e2e" src="https://img.shields.io/badge/CI-pytest%20%2B%20fixture-brightgreen?style=flat-square"></a>
  <img alt="no network calls" src="https://img.shields.io/badge/network-none-lightgrey?style=flat-square">
</p>

> **两个 agent 改了同一个测试，`git merge` 说干净。Premerge 在合并前把它们撞在一起，逼你记录一次 keep / merge / drop。**

Premerge 是一个面向并行编码 agent 的合并前意图碰撞台账。它读取每条分支相对 merge-base 的 diff，把变更归一化成四类可比较的 key，列出重复与分叉，用一个退出码卡住合并，直到你为每一对硬碰撞写下决定。决定保存在仓库里的 `.premerge/ledger.yaml`，随 PR 一起评审。

- 四类 claim：`test_fix`、`symbol_add`、`migration_add`、`dep_bump`
- 所有匹配都是归一化字符串比较：不调用模型，不需要网络
- 单进程、单仓库、只读 git；台账是一个可 diff 的 YAML 文件

<h2><img src="./assets/icons/bulb.svg" width="22" height="22" alt=""> 问题不在冲突，而在重复</h2>

给每个 agent 一份 brief、让它们并行改同一个仓库，是把交付时间除以 N 的常见做法。危险在于 git 的比较单位是文本行：两个 agent 在不同行修同一个失败测试、在同一个迁移目录下各挂一个 Alembic revision、把同一个 helper 写进两个文件，`git merge` 都会给你一个干净的结果。重复要等到合并之后才以返工、双份迁移、以及 reviewer 逐对比较的 O(N²) 注意力成本出现。

这些重复有共同形状：它们落在同一个 `(kind, key)` 上，只是文本不重叠。Premerge 只做这一件事——在合并前把相同或分叉的 key 列出来，并为每一对留下一份可审计的决定。

当并行 agent 的分工语言是“你负责这个 skill / 这个测试 / 这个迁移”时，两份 brief 指向同一处已有定义并不罕见。单个仓库的并行 writer 从一两个变成 N 之后，重复开始从轶事变成结构性问题；这正是这层台账值得存在的规模。

<h2><img src="./assets/icons/download.svg" width="22" height="22" alt=""> 安装</h2>

v0.2.0 从源码安装，需要 Python 3.12+。下面的克隆地址就是发布仓库：

```bash
git clone https://github.com/SuperMarioYL/premerge
cd premerge
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install .
premerge --version            # 0.2.0
```

运行时依赖只有 `typer`、`PyYAML`、`rich`。没有服务、数据库或 API key。开发安装用 `pip install -e '.[dev]'`，测试用 `pytest -q`。

<h2><img src="./assets/icons/bolt.svg" width="22" height="22" alt=""> 快速开始</h2>

仓库自带一个确定性的 fixture：`demo/fixture/make_fixture.sh` 会创建六条分支，其中 `agent-auth` 和 `agent-refresh` 从不同行修同一个 `test_token_refresh`，`agent-migrate-a` 和 `agent-migrate-b` 在同一个 `down_revision` 上各挂一个 Alembic revision。以下命令在仓库根目录执行（承接上一节的安装），可以原样粘贴：

```bash
# 1. 建 fixture 并进入仓库
bash demo/fixture/make_fixture.sh /tmp/premerge-demo/repo
cd /tmp/premerge-demo/repo

# 2. 写 .premerge/config.yaml
premerge init

# 3. 扫描仓库里全部六条 agent 分支
premerge scan --base main \
  --branch agent-auth --branch agent-refresh \
  --branch agent-migrate-a --branch agent-migrate-b \
  --branch agent-deps-a --branch agent-deps-b
```

```
COLLISION hard  migration_add  migration::migrations/versions::down_revision=base00000000
  agent-migrate-a migrations/versions/2024_07_24_1113-1dd9fa5b38ff_add_token_scope.py:1  @@ -0,0 +1,18 @@
  agent-migrate-b migrations/versions/0335b1eb9c40_add_batch_item_id_to_messages.py:1  @@ -0,0 +1,21 @@
  decision: UNRESOLVED
COLLISION hard  test_fix       test::tests/test_auth.py::test_token_refresh
  agent-auth     tests/test_auth.py:4  @@ -9 +9 @@ def test_token_refresh():
  agent-refresh  tests/test_auth.py:4  @@ -18 +18 @@ def test_token_refresh():
  decision: UNRESOLVED
COLLISION soft  dep_bump       dep::pyproject.toml::httpx
  agent-deps-a   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  agent-deps-b   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  decision: UNRESOLVED
COLLISION soft  symbol_add     symbol::python::bump_guard
  agent-deps-a   src/app/deps_a.py:4  @@ -0,0 +1,5 @@
  agent-deps-b   src/app/deps_b.py:4  @@ -0,0 +1,6 @@
  decision: UNRESOLVED
4 collisions, 0 decided, 2 blocking
ledger: .premerge/ledger.yaml
```

`gate` 在硬碰撞没有决定时以 1 退出；soft 碰撞只警告，不阻塞：

```bash
premerge gate; echo "exit=$?"
```

```
BLOCKING hard  migration_add  migration::migrations/versions::down_revision=base00000000
  branches: agent-migrate-a, agent-migrate-b
  decide:   premerge board --decide c72f37262=keep|merge|drop
BLOCKING hard  test_fix       test::tests/test_auth.py::test_token_refresh
  branches: agent-auth, agent-refresh
  decide:   premerge board --decide c5efeaab2=keep|merge|drop
warning  soft  dep_bump       dep::pyproject.toml::httpx
warning  soft  symbol_add     symbol::python::bump_guard
2 blocking collisions, 2 soft warnings
exit=1
```

为两条硬碰撞记下决定，台账状态变为 `DECIDED`，gate 放行：

```bash
premerge board --decide c5efeaab2=merge --decide c72f37262=merge --note "merge both hard pairs"
premerge gate; echo "exit=$?"
```

```
warning  soft  dep_bump       dep::pyproject.toml::httpx
warning  soft  symbol_add     symbol::python::bump_guard
premerge gate: clean
exit=0
```

最后把碰撞矩阵渲染成可以贴进 PR 的 markdown：

```bash
premerge report
```

collision id 由 `(kind, key, branches)` 的内容哈希得到；在这个 fixture 上固定为 `c5efeaab2` 和 `c72f37262`，换仓库时从上一条 `gate` 输出里取。

`gate` 不只检查台账里的状态：它会重新解析台账记录的 `base` 和每条分支 SHA，并在仓库里存在未扫描的非 base 分支时直接失败，提示重跑 `premerge scan`；如果在 `premerge init` 写出的 `.premerge/config.yaml` 里加了 `branches` glob 列表，就只校验命中的分支。分支在扫描后新增提交、`base` 移动或分支无法解析时，`gate` 以非零退出并拒绝输出 `premerge gate: clean`。重扫时每条决定绑定碰撞 claims 的指纹（path / line / hunk / sig）；分支改写导致指纹变化时，旧决定不会被沿用，碰撞回到 `UNRESOLVED` 并在输出里要求重新确认。

<h2><img src="./assets/icons/terminal.svg" width="22" height="22" alt=""> 演示</h2>

一段约 26 秒的真实终端录像，覆盖 `init → scan(六条分支) → gate(1) → board → gate(0) → report`：

```bash
asciinema play docs/demo/premerge-demo.cast
```

录像文件是 [`docs/demo/premerge-demo.cast`](./docs/demo/premerge-demo.cast)（asciicast v2）。GitHub 不会直接播放 `.cast`，用 `asciinema play` 打开，或 `asciinema convert -f raw docs/demo/premerge-demo.cast -` 查看纯文本（asciinema 3.x 的 `cat` 需要至少两个文件，不能这样用）。录制方式、环境与复现步骤见 [`docs/demo/README.md`](./docs/demo/README.md)。

<h2><img src="./assets/icons/sitemap.svg" width="22" height="22" alt=""> 工作原理</h2>

```
git diff (subprocess, read-only)
  └─ diff.py     每个 branch 相对 merge-base 的 hunk
     claims.py   归一化为 Claim[]（Python ast / JS-TS / Go / 依赖清单 / Alembic）
     collide.py  按 (kind, key) 分组 → Collision[] + severity，并给出 blockers / warnings
     ledger.py   读写 .premerge/ledger.yaml，应用 decision
     board.py    终端台账与交互式 keep / merge / drop
     cli.py      Typer 命令入口；gate 子命令按 collide.blockers 的结果决定退出码
```

四类 claim 与它们的 key：

| kind | key | 说明 |
| --- | --- | --- |
| `test_fix` | `test::<path>::<Class::test_name>` | pytest node id 去掉参数后缀。模块级测试省略 `Class::`；同名方法在不同 class 下是两个 key |
| `symbol_add` | `symbol::<lang>::<normalized_name>` | 新增的函数 / 类 / 方法名，归一化为小写与下划线 |
| `migration_add` | `migration::<directory>::<revision>` | 读取文件体内的 `revision` 字面量，不依赖文件名模板；同时解析 `down_revision` |
| `dep_bump` | `dep::<manifest>::<package>` | 支持 `pyproject.toml`、`package.json`、`go.mod` 与 `requirements*.txt` |

`test_fix` 的 key 落在测试定义上：`tests/test_segment.py::TestSegmentSingle::test_rejects_empty` 与 `::TestSegmentLongText::test_rejects_empty` 是两个 claim，不会相撞；同一个参数化函数的多行改动是同一个 key。`migration_add` 的 revision 以文件体内的字面量为准，因为真实仓库里 gpustack 用日期在前的文件名，dify/letta 用 revision 在前的文件名。

什么算碰撞、什么阻塞合并：

| 情形 | 级别 | `gate` |
| --- | --- | --- |
| 同一测试定义、同一迁移 revision | hard | 阻塞 |
| 同一目录下两个不同 revision、同一个 `down_revision`（Alembic 分叉） | hard | 阻塞 |
| 同一路径新增同名 symbol | hard | 阻塞 |
| 同一 manifest 同一 package 的版本要求不同 | soft | 警告 |
| 不同路径新增同名 symbol | soft | 警告 |
| 两条分支对同一 package 写下相同版本要求 | — | 放行（这是同意，不是碰撞） |

台账本身是 `.premerge/ledger.yaml`，schema 版本为 1：

```yaml
schema: 1
scan:
  base: main
  base_sha: 8aa739af6053e8ae5f3113678f17b0af2479e5f6
  branches: [agent-auth, agent-refresh]
  refs:
    agent-auth:
      tip: 0b52ff1b41203b2d2617da6be3aaa9534219f019
      merge_base: 8aa739af6053e8ae5f3113678f17b0af2479e5f6
    agent-refresh:
      tip: bf960961130f75dc07a2484a1f474d7a15a972df
      merge_base: 8aa739af6053e8ae5f3113678f17b0af2479e5f6
claims:
  - agent: agent-auth
    branch: agent-auth
    base: main
    kind: test_fix
    key: test::tests/test_auth.py::test_token_refresh
    path: tests/test_auth.py
    line: 4
    hunk: '@@ -9 +9 @@ def test_token_refresh():'
    sig: 'def test_token_refresh():'
collisions:
  - id: c5efeaab2
    kind: test_fix
    key: test::tests/test_auth.py::test_token_refresh
    claims: [agent-auth, agent-refresh]
    severity: hard
    status: DECIDED
    fingerprint: bc09dc5a86043561
decisions:
  - collision_id: c5efeaab2
    choose: merge
    winner: agent-auth
    note: merge both assertions
    by: supermario_leo
    at: '2026-01-02T00:00:00+00:00'
    fingerprint: bc09dc5a86043561
```

`premerge init` 写出的配置可以逐类开关提取器；另外可选 `branches` glob 列表限定 `gate` 的扫描范围（示例里扫描全部六条分支，所以不写这个键）：

```yaml
schema: 1
base: main
kinds:
  test_fix: true
  symbol_add: true
  migration_add: true
  dep_bump: true
```

同一组 commit 重复 `scan` 会得到逐字节相同的 `ledger.yaml`：scan 记录解析后的 `base_sha` 和每条分支的 `{tip, merge_base}`，claims、collisions 与 decisions 都有稳定排序，文件里没有墙钟字段。`decisions[].at` 取的是 winner 分支 commit 的 committer 时间戳（UTC），由 commit 本身决定，与扫描时间无关。查看单条碰撞用 `premerge show <id>`：

```
$ premerge show c5efeaab2
collision c5efeaab2
  kind:     test_fix
  key:      test::tests/test_auth.py::test_token_refresh
  severity: hard
  status:   DECIDED
  claims:
    agent-auth     tests/test_auth.py:4  @@ -9 +9 @@ def test_token_refresh():
    agent-refresh  tests/test_auth.py:4  @@ -18 +18 @@ def test_token_refresh():
  decision: DECIDED merge winner=agent-auth  note: merge both assertions
```

六条分支一起扫描时，fixture 的完整台账是四类碰撞各一条：

```
$ premerge scan --base main --branch agent-auth --branch agent-refresh --branch agent-migrate-a --branch agent-migrate-b --branch agent-deps-a --branch agent-deps-b
COLLISION hard  migration_add  migration::migrations/versions::down_revision=base00000000
  agent-migrate-a migrations/versions/2024_07_24_1113-1dd9fa5b38ff_add_token_scope.py:1  @@ -0,0 +1,18 @@
  agent-migrate-b migrations/versions/0335b1eb9c40_add_batch_item_id_to_messages.py:1  @@ -0,0 +1,21 @@
  decision: UNRESOLVED
COLLISION hard  test_fix       test::tests/test_auth.py::test_token_refresh
  agent-auth     tests/test_auth.py:4  @@ -9 +9 @@ def test_token_refresh():
  agent-refresh  tests/test_auth.py:4  @@ -18 +18 @@ def test_token_refresh():
  decision: UNRESOLVED
COLLISION soft  dep_bump       dep::pyproject.toml::httpx
  agent-deps-a   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  agent-deps-b   pyproject.toml:6  @@ -6 +6 @@ dependencies = [
  decision: UNRESOLVED
COLLISION soft  symbol_add     symbol::python::bump_guard
  agent-deps-a   src/app/deps_a.py:4  @@ -0,0 +1,5 @@
  agent-deps-b   src/app/deps_b.py:4  @@ -0,0 +1,6 @@
  decision: UNRESOLVED
4 collisions, 0 decided, 2 blocking
ledger: .premerge/ledger.yaml
```

命令一览：

| 命令 | 作用 |
| --- | --- |
| `premerge init` | 写 `.premerge/config.yaml` |
| `premerge claims --branch <rev>` | 输出单条分支的 YAML / JSON claims |
| `premerge scan --branch a --branch b` | 提取多条分支并写 ledger |
| `premerge show <id>` | 打印一条碰撞的两侧位置 |
| `premerge board` | 交互式或 `--decide` 记录 keep / merge / drop |
| `premerge gate` | 有未决硬碰撞、分支或 base 已变动、或有未扫描的范围内分支时非零退出 |
| `premerge report --format md` | 渲染可粘贴的碰撞矩阵 |

v0.2 的边界：提取器覆盖 Python、JavaScript/TypeScript、Go；symbol 按归一化名字比较，不做类型解析或跨语言解析；决定只写台账，不执行（不会自动 revert、删分支或强制合并）；台账按单仓库工作，不跨仓库或跨组织。硬碰撞的判定是固定的字符串规则，所以精确率取决于 key 的设计——这也是它不需要模型、可以在内网运行的原因。

<h2><img src="./assets/icons/route.svg" width="22" height="22" alt=""> 与相邻工具的分工</h2>

| 工具 | 负责 | 不负责 |
| --- | --- | --- |
| `git merge` / PR 冲突检测 | 文本行是否重叠 | 同一意图、不同行的重复 |
| 资源租约 / worktree 隔离 | 谁持有端口、目录或锁 | 两个 agent 是否做了同一件事 |
| 单 agent 计划看板 | 一个 agent 的进度 | 跨 agent 的重复与分叉 |
| Premerge | 归一化 key 的重复与分叉，以及一次显式决定 | 语义相似、自动改代码、托管服务 |

<h2><img src="./assets/icons/credit-card.svg" width="22" height="22" alt=""> 付费</h2>

核心 CLI 以 MIT 许可证开源，仓库里的全部能力现在就能免费用：单仓库、单进程、只读 git，没有托管服务，也没有授权校验或 entitlement 机制。

面向团队的付费版本尚未发布。下面是计划中的构成（价格均为估算，只有书面报价才作数），现在既不销售也不承诺：

- **两周试点**（计划中）：¥8,000–15,000 / 一个仓库（估算）。计划包含按你的分支布局适配 fixture、两次评审工作坊、一份团队 policy pack（YAML）和一份书面的碰撞报告。
- **年度团队授权**（计划中）：¥400–800 / 席 / 年（估算），10 席起。计划包含 policy pack 与台账审计导出。
- **交付方式**（计划中）：以内网可用的方式交付，支持对公转账、可开增值税专用发票。v0.2.0 没有托管服务，本仓库也没有任何与授权相关的代码。

在付费版本可用之前，上述内容都是待定的服务范围，不是 v0.2.0 的功能；需要时通过下面这一次通话联系。

开始方式是一次 45 分钟的通话：你镜像一个仓库，我们现场运行 `premerge scan --base main --branch <a> --branch <b>`。如果出现硬碰撞，你可以在试点可用时按采购单签两周试点；如果没有，我们也会如实告诉你。价格均为估算，以书面报价为准。

<h2><img src="./assets/icons/route.svg" width="22" height="22" alt=""> 路线图</h2>

- **v0.2.0（当前）**：`claims` / `scan` / `board` / `gate` / `report` 全部可用；台账绑定扫描时的 commit SHA 与 claims 指纹，`gate` 对过期台账和未扫描分支 fail closed；六分支 fixture；81 个测试；中英文文档与终端录像。
- **下一步（候选，未承诺）**：Java / Rust 提取器；GitLab CI 模板；把 `report` 的 markdown 自动贴到 PR 的 GitHub App / GitLab bot；面向团队的托管决定审计；issue tracker 同步。
- **不在计划内**：自动执行决定（revert / 删分支 / 强制合并）、用 LLM 做语义相似度、跨仓库台账。

<h2><img src="./assets/icons/file-text.svg" width="22" height="22" alt=""> 许可证</h2>

MIT。见 [LICENSE](./LICENSE)。

<p align="center"><sub><a href="./LICENSE">MIT</a> © 2026 SuperMarioYL</sub></p>
