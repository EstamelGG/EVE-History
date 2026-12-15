# EVE History · EVE 物品档案

按中文、英文或 Type ID 查找 EVE Online 物品，浏览当前静态资料、按日期排列的变更历史，或选择两次正式服更新，对照属性、图标、模型和贴图。

## 本地运行

需要 Python 3.12、curl 和互联网连接。首次构建下载公开数据，解压和解析时需要约 2 GB 可用磁盘空间。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python update.py --output _site
```

打开 `_site/index.html`。复制时保留整个 `_site` 目录。目录、属性和差异支持离线浏览。原文和部分历史图标需要联网。

重复构建时使用新的输出目录，如 `.venv/bin/python update.py --output _site-next`。构建数据默认缓存在 `.cache/`，可用 `--cache` 指定位置。缓存无需提交或发布。

按 `/` 聚焦物品搜索，按回车打开首条结果。在目录内按上下方向键切换物品。对比页会保留选中的两个版本，点击 A 或 B 可输入 Build 号或日期查找版本。数值旁的变化量按 B 减 A 计算。

## 每日更新

将独立仓库的 Settings → Pages → Source 设为 GitHub Actions。首次在 Actions → Update EVE item history → Run workflow 运行默认分支。手动运行会强制重建。

默认分支上的工作流每天 13:37 UTC（北京时间 21:37）检查下列来源。

- [Hoboleaks](https://github.com/Inomares/hoboleaks) 的 Tranquility 补丁页面。根据路径和 Git 文件哈希检查新增与修订，忽略测试服单独更新。
- [EveSDE_3.0](https://github.com/EstamelGG/EveSDE_3.0/releases) 的正式版属性数据库和图标。校验两个压缩包的 SHA-256，并从 [CCP](https://developers.eveonline.com/static-data) 读取相同 Build 的物品及图形定义。
- Shipyard 的公开资源索引。只读最新的默认外观路径。页面分别注明资料和外观索引的 Build，历史事件全部来自 Hoboleaks。

工作流先与站点的 `history-version.json` 对比。数据和生成器均未变化时，跳过缓存恢复、构建和部署。手动运行也会复用缓存。

- 首次构建从固定版本的 Hoboleaks 归档解析全部正式服页面。之后按 Git 文件哈希复用解析结果，只下载并解析新增或修订的页面。解析器变更或缓存被清除后会重新解析全部页面。
- 属性库和图标按 SHA-256 缓存，CCP 静态数据按 Build 缓存，Shipyard 索引按 Build 和补丁号缓存。四者独立更新。
- 每次构建都会按时间重新合并全部记录，推算文件前序哈希并生成完整站点。修订早期补丁时，后续对比也会随之更新。页面缺失、时间线缩短、校验失败或必要数据不可用时，保留已发布版本。

工作流只发布静态站点，无需 R2 写入密钥。GitHub 可能[清理不活跃的缓存](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching)。定时触发可能延迟，公开仓库连续 60 天没有活动时 GitHub 会停用定时工作流，详见 [GitHub 的 schedule 说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)。

## 数据边界

按对比页生成时间排序，CET 转 UTC，优先使用同一版本对的 `_Fixed` 页。直接变更依据 Type ID 归属，不能定位物品的公共规则不计入。默认外观的文件路径关联属于推断，会过滤明确新增前和移除后的文件观测。文件旧值优先采用页面给出的旧哈希，缺失时取该路径上次观测。未记录的旧值保持未知。

比较区间为较早页面之后到较晚页面为止。每个字段聚合为首次旧值和最后新值，单列恢复原值的字段，标记归档断点及不连续记录。未见记录不能证明内容相同。

EVE Online 及相关游戏素材归 CCP hf. 所有。本工具为非官方项目。
