# EVE History · EVE 物品档案

用中文名、英文名或 Type ID 搜索 EVE Online 物品，查看当前资料、正式服变更历史和版本差异。右上角的 **EN / 中文** 可切换界面语言。历史页可多选标签，命中任一标签的版本都会保留。切换语言会保留筛选。

## 查看一次图标变更

以帕拉丁级（`28659`）为例，在「变更历史」选「图标文件」，展开 2018-12-11 的 Build 1434771，再打开「默认外观与资源对比」。这条记录比较的是 Hoboleaks 页面指定的 **1431049 → 1434771**。已有报告时可查看两侧图标、默认外观 DNA、资源路径、文件大小和解析诊断，并导出 JSON。

这次图标从 6,918 字节变为 7,262 字节，两版默认 DNA 都是 `ab1_t2:carthum:amarr`（船体、阵营、种族）。15 个资源中有 3 份 BLACK 定义变化，主模型 `ab1_t2.gr2` 和船体直接绑定的三张贴图均未变。仅凭这些记录无法确定图标变化的原因。

按 `/` 聚焦搜索，回车打开首条结果，上下方向键在目录内切换物品。「版本对比」可按 Build 或日期选 A、B，数值差按 B 减 A 计算。

## 本地初始化和断点续采

需要 Python 3.12 或 3.13、curl 和网络连接。在仓库根目录运行以下命令。Windows PowerShell 示例使用 Python 3.13。

```powershell
py -3.13 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
& $python update.py --max-types 0 --output _site
```

在 Linux 或 macOS 上可用以下命令。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python update.py --max-types 0 --output _site
```

以上命令在新目录生成包含物品和补丁时间线的空报告站点，不采集飞船。已有完整 `data/` 时可跳过初始化，用 `update.py --archive data --output _site-next` 构建并更新本地档案。

首次全量采集在本地完成。以下命令共用同一份站点和缓存，Linux 或 macOS 将 `& $python` 换成 `.venv/bin/python`。

```powershell
& $python collect_history.py --site _site --cache .cache/assets --dry-run
& $python collect_history.py --site _site --cache .cache/assets --all
& $python local_backfill.py --site _site --cache .cache/assets --archive data
& $python -m unittest discover -s tests
```

- `--all` 取消采集预算，默认每 16 艘原子保存一批到 `.cache/assets/reports/fleet/`。中断后保留站点和缓存，重复同一条 `--all` 命令即可续采。不要中途重建时间线或更换飞船名单。
- 打包器按站点中的触发补丁和飞船名单检查本地缓存，只读站点和缓存，不下载。缺项、无效报告、历史数据不可用或缺少诊断的部分解析会阻止打包。排查原因后可在采集命令加 `--retry-failed`，再重跑打包。打包中断也可重复执行，已发布的前缀必须与当前选择一致。
- 核对 `data/manifest.json`、`data/current/ships.json.gz` 和 `data/history/<year>.json.gz` 后，将整个 `data/` 随配套代码提交到默认分支（本仓库为 `main`）。不要提交 `.cache/` 或站点。清单水位是最后检查过的完整补丁 `[stamp, previous, build, stem]`，包括未触发采样的补丁。快照保存最近一次采样的全船资料，按年存储的逆向差异可以逐次还原旧样本及其当版依据。水位可以比快照更新。

打开 `_site/index.html`，复制站点时保留整个目录。目录、属性、变更记录和已写入的报告可离线浏览。原文、未缓存的图标和外部资源链接需要联网。再次构建请指定新目录，例如 `--output _site-next`。

### 官方索引受保护的缺口

本地打包时，可标记 CCP 明确返回 `This Binary Index is protected.` 的 Build。若官方主清单 `https://binaries.eveonline.com/eveonline_<build>.txt` 返回 HTTP 403，须人工核对请求地址、Build 编号和响应，确认该版主清单确实受限后才可标记。单个资源的 403、超时、缓存缺失或解析失败都不能作为依据。

例如，确认 Build 1203324 受保护后，使用下面的打包命令。多个已确认的 Build 可分别重复传入 `--protected-build`。

```powershell
& $python local_backfill.py --site _site --cache .cache/assets --archive data --protected-build 1203324
```

打包器保留已有的有效报告，仅为涉及指定 Build 的缺失报告写入保护标记。每日增量只捕获明确的 `ProtectedBinaryIndex` 异常来标记缺口，普通 HTTP 403 不会自动获得保护标记。

若只有一侧受限，另一侧可用该 Build 与自身对比，结果保存在 `<cache>/reports/sides/<build>.json.gz`（此处 `<cache>` 为 `--cache` 指定的目录）。打包时只取可用侧的同版资料，包括类型表收录状态、图标、默认 DNA、资源键和大小。自对比用于提取单版资料，不证明两个版本的资源相同。受限侧保持空值，收录情况未知。

## 按补丁补采默认外观

本地全量采集以该站点 SDE 的全部飞船 Type ID（`categoryID = 6`）为固定名单。日常增量对新触发项使用当次名单，历史样本保留原名单。只要其中一艘船的关联 PNG 有两个有效且不同的内容哈希、`iconID` 有明确的新旧值变化，或 `graphicID` 从一个有效值切换到另一个有效值且同一补丁记录了新 ID 对应的图标文件（含新增），就对该 Hoboleaks 补丁的前后 Build 比较**名单内每艘船**的默认资源依赖，包括自身图标未变的船。一个补丁有多个触发项也只比较一轮。图标首次收录、单独的属性调整或贴图更新不会触发采集。

本地 `collect_history.py` 默认使用全船模式。加 `--icons-only` 可沿用旧模式，只比较自身图标有变化的物品，包含非飞船。全船模式下，补采命令的 `--type-id` 只限制要采集的船，仍从全部飞船查找触发补丁。

`collect_history.py` 会原地更新 `--site` 指定的站点，建议对副本操作。以下 PowerShell 示例只需首次复制站点。续跑时复用同一副本和缓存。

```powershell
if (-not (Test-Path -LiteralPath _site-check)) {
    Copy-Item -LiteralPath _site -Destination _site-check -Recurse
}
& $python collect_history.py --site _site-check --type-id 28659 --after 1434771 --dry-run
& $python collect_history.py --site _site-check --type-id 28659 --patch 196 --cache .cache/assets
```

`--dry-run` 不下载也不写入。核对输出中前后 Build，再使用该行从 0 开始的补丁索引。示例时间线中为 `196`。归档修订后索引可能移动，`--after` 也可能命中多条记录。补采后打开 `_site-check/index.html`，搜索 `28659` 查看历史。

- 不加 `--all` 时，`collect_history.py` 默认从新到旧，每次最多 1 对、128 艘。可用 `--max-pairs` 和 `--max-types` 调整，复用不占额度。只采单船或使用 `--icons-only` 无法替代全船初始化。
- `update.py --cache` 指向构建缓存根目录（默认 `.cache`），采集器和打包器的 `--cache` 直接指向其中的 `assets` 目录。
- 解析器升级后，给 `collect_history.py` 加上 `--refresh`，可在指定范围和 `--max-pairs`、`--max-types` 预算内重算已成功的报告，避免一直复用旧结果。
- 在补采命令后加 `--offline` 只使用本地缓存。缺少历史输入时仍可能写入不完整的报告。仅查看候选请用 `--dry-run`。
- 如需转换旧站副本，`--strip-legacy` 会清理旧路径关联并重写全部分片。旧数据无法补出原先未收录的图标路径，完整迁移请重新构建。

## 怎样理解报告

采集器按补丁两侧的 Build 分别读取 CCP 历史类型表、图形或图标定义及资源索引，再从默认 DNA 和 BLACK 元数据解析资源。新构建不再依赖 Shipyard。清单只涵盖能从默认外观解析出的引用。采集器根据资源索引比对文件，无需批量下载模型和贴图。清单不涵盖所有可选涂装，也不能证明哪些文件实际参与了图标渲染。

| 界面状态 | 含义 |
| --- | --- |
| 待采集 | 补丁已触发采集，该船在此补丁下尚无报告。 |
| 解析完整 | 两侧收录情况已确定，已收录侧的默认素材解析完整。 |
| 部分解析 | 有历史依据，但部分关联或素材无法核实。请查看诊断。 |
| 历史数据不可用 | 两侧都缺少可用的历史图形依据。 |
| 官方索引受保护 | 「全部已采集」标明受限 Build。可用侧按类型表显示已收录或未收录，受限侧保持未知。无法跨版比较，单侧资源均标为「未确认」。导出 JSON 保留 `status: "unavailable"`、`protectedBuilds` 和单侧资料，文件的 `change` 为 `"unknown"`。 |
| 不适用 | 两侧均未收录，或没有适用的默认 DNA。旧模式中也包括已确认图标及路径未变。 |

全船报告含 `fleet: true`。前后两侧各用同一 Build 的类型表、图形表和资源索引建立关联，不用当前 SDE 的图形 ID 回填历史。`present: true` 表示该版收录了这艘船，`false` 表示已读取该版类型表并确认未收录，`null` 表示历史资料缺失或读取失败，无法判定。只有确认未收录时，才可将该侧视为空依赖集。

单侧「已核实」只表示同版类型表确认了物品与图形或图标的关联，且同版资源索引中有对应图标。仅靠补丁线索或图形回退无法核实该关联。

同一路径两侧都有资源键时可判断变化或未变。只有报告解析完整，单侧缺失才能判为新增或移除，否则显示未确认。文件大小取原始字节数，未知值不能当作零。

## 数据来源与每日更新

[Hoboleaks](https://github.com/Inomares/hoboleaks) 提供 Tranquility 补丁记录。按页面生成时间转为 UTC 后排序，同一版本对优先使用 `_Fixed`。文件旧值优先取原页，缺失时可沿用同路径上次观测。归档断点之间没有记录，不能据此认定文件未变。区间对比从较早页面之后算到较晚页面，按字段汇总首次旧值和最后新值，单列恢复原值的字段。

当前属性和图标来自 [EveSDE_3.0](https://github.com/EstamelGG/EveSDE_3.0/releases)，构建时校验压缩包 SHA-256，并使用同 Build 的 [CCP 静态数据](https://developers.eveonline.com/static-data) 定位候选图标。历史关联以对应版本的资料为准。

先在默认分支提交已验证的档案，再在 Settings → Pages 中选择 GitHub Actions。工作流 **Update EVE item history** 每天 13:37 UTC（北京时间 21:37）检查上游，也可在默认分支手动运行。缺少档案、校验失败或水位回退时停止。手动和定时检查都比较已发布的 `history-version.json` 与上游、生成器和档案指纹。输入一致就跳过构建、提交和部署。

工作流只对水位之后、涉及飞船图标的新补丁解析全船默认资源。未触发时仅推进检查水位，历史缺口和旧报告不会自动补采。上游时间线缺失水位或已归档的补丁时需在本地核对。Actions 缓存用于加速，长期进度以默认分支的档案为准。

只读作业生成站点。仅当 `data/` 有差异时，独立机器人作业才取得仓库写权限，基于构建时的提交正常推送该目录。分支规则需允许机器人推送。远端分叉时推送失败，不强推，重新从默认分支运行即可。部署前再次核对分支头。若档案已推送而 Pages 部署失败，可重跑失败的部署作业，或重新手动运行整个工作流。后者读取最新分支和线上指纹，复用已保存样本，重新发布站点。

EVE Online 及相关游戏素材归 CCP hf. 所有。本工具为非官方项目。
