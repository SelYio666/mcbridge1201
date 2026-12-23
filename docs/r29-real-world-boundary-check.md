# R29 跨加载器边界验证纪要（脱敏版）

> **性质与边界标记**：本文记录一次在本地自有 **Forge 1.20.1（`47.4.20`，`DataVersion 3465`）** 真实长期存档上执行的**只读能力边界验证**（使用冻结提交 `7945fb3`，**不修改任何代码**）。
> - **不计入 Fabric 1.20.1 → 1.21.1 主路线验收**，不构成转向 Forge 适配的依据。
> - **已严格脱敏**：不包含本机路径、存档原始目录名、玩家身份、UUID、坐标原文、聊天记录或任何私人内容。
> - **安全核验**：未启动游戏、未执行模组 JAR、未复制或读取 `1.42 GB` 的 `DistantHorizons.sqlite`、未上传存档。`level.dat` 体检前后 SHA-256 一致（未改动原档）。

## 一、样本与运行环境概况

| 项目 | 脱敏数据 |
| --- | --- |
| 游戏版本与加载器 | Minecraft Java `1.20.1`（`DataVersion 3465`）· Forge `47.4.20`（实例内含 Connector） |
| 游玩痕迹 | 统计约 `11.15` 小时；单名玩家记录 |
| 区域与磁盘规模 | `536` 个主世界 `.mca` 文件（其中 `84` 个有效文件共约 `277.07 MB`，`452` 个为 `0` 字节空文件）；另有 `entities/`（`45` 文件、`5.75 MB`）、`poi/`（`54` 文件、`1.03 MB`）、`data/DistantHorizons.sqlite`（`1,491,451,904` 字节 / 约 `1.42 GB`） |
| 当前实例 `mods/` 状态 | 仅剩 `14` 个 JAR（**原始完整模组清单缺失或已被删减**） |
| 验证方式 | 直接调用冻结的 `tools/inventory.py world` 与 `tools/preflight.py <world> <empty_target_mods>`（默认脱敏输出，空目标目录仅用于检验缺清单场景下的命名空间反推能力） |

## 二、性能与资源实测

| 命令 | 退出码 | 耗时 | 峰值工作集（RSS） | 输出大小 |
| --- | --- | --- | --- | --- |
| `python -B tools/inventory.py world <world>` | `0` | `95.76 s` | `40.8 MB` | `651,510 B`（JSON） |
| `python -B tools/preflight.py <world> <empty_mods>` | `0` | `87.12 s` | `40.8 MB` | `5,558 B`（脱敏 JSON） |

> 备注：外部包装脚本最初使用 `PIPE` 未及时读取超过 64 KB 的 stdout 导致阻塞；改用文件重定向后正常完成。属于调用方式问题，非工具自身缺陷。

## 三、关键统计（区分已识别 / 未识别 / 无法判断）

### 1. 已识别并读取

- **区块（主世界）**：`84` 个有效 `.mca` 文件全部读出 `37,859 / 37,859` 个已分配区块。
- **玩家数据**：`1` 名玩家，`0` 问题；随身库存 `8` 堆（含多款模组物品），末影箱 `0` 堆。
- **原版容器（共 `1,084` 个）**：箱子 `1,007`、木桶 `49`、熔炉 `22`、漏斗 `3`、发射器 `2`、酿造台 `1`。
  - **`56` 个有物品容器**：共读取 **`691` 堆直接物品**（含多款枪械、武器、工具、饰品与拓展模组物品）。
  - **`60` 个明确空容器**：读到空物品列表。
  - **`968` 个战利品表箱**：正确标为 `unresolved_loot_table`（未核实，未误判为空箱）。

### 2. 已计数但未解码内容（`opaque` / 未知明细）

- **其他方块实体**：共 **`48` 种、`7,161` 个实例**（仅统计 ID 与数量，未解析内部槽位或运行状态）。
  - 按命名空间：`create` `4,104`、`minecraft` `1,601`、`quark` `764`、`copycats` `585`、`alexsmobs` `45`、无命名空间 `DUMMY` `22`、`farmersdelight` `16`、`vs_eureka` `8`、`dyairdrop` `6`、`easy_villagers` `3`、`tconstruct` `3`、`toughasnails` `2`、`everyxhotpot` `1`、`pocket-repose` `1`。
  - 其中包含可存物但未解码的模组容器，如 `quark:variant_chest`（`16`）、`quark:variant_trapped_chest`（`8`）。
- **其他待核实项**：`invalidIds: 1`（无命名空间 `DUMMY` ×`22`）、`blindStacks: 1`、`inner.unresolved: 1`。
- **空区域文件**：主世界 `452` 个 `0` 字节 `.mca` 文件被标记为 `short_region_header`（`region_issues: 452`）。

### 3. 完全未检查（当前工具盲区）

- 非原版容器与机器内部库存/状态（如 `quark` 变体箱、`create`、`farmersdelight`、`easy_villagers`、`tconstruct` 等）。
- 任务与队伍进度：`ftbquests/`（`701 B`）、`ftbteams/`（`64 B + 380 B`）。
- 全局模组持久化文件与大体积数据库：`data/` 下的 `vs_ship_data.dat`、`alexsmobs_world_data.dat`、`citadel_world_data.dat`、`zombiegame_data_saver.dat`、`seasons.dat`、`pmweather_*.dat` 及 `1.42 GB` 的 `DistantHorizons.sqlite`。
- `entities/`（`45` 个文件 / `5.75 MB`）、非方块实体模组方块。
- 未观察维度：下界、末地无区域文件（`not_observed`）。
- 跨加载器兼容性：工具面向 Fabric 1.21.1 对照，**无法判断** Forge / NeoForge 1.21.1 下的模组可用性。

## 四、实际发现与产品价值

1. **在缺原始模组清单时展现出清晰增量价值**：实例 `mods/` 仅剩 `14` 个 JAR，单靠目录清单或普通备份无法还原真实依赖风险；R29 只读扫描存档反推出了 **`20` 个存在持久化数据的非原版命名空间**，直接暴露大量已不在当前 `mods/` 中的模组残留（如 `create`、`quark`、`copycats`、`alexsmobs`、`tconstruct`、`farmersdelight`、`vs_eureka`、`tacz`、`pvz_myh`、`excompressum`、`spartanweaponry`、`spartanshields`、`mutated_items` 等）。
2. **工具的保守边界表现良好**：`968` 个战利品表箱、`7,161` 个未解码方实体、`1` 个盲区堆和 `22` 处 `DUMMY` 残留均未被误判为“空”或“安全”。
3. **再次印证核心定位**：真实整合包盲区巨大，MCBridge 不能承诺无损，核心价值是**在试升前低成本（~90 秒 / 41 MB 内存）看清风险、残留与未知项**。

## 五、已登记待办（冻结期间不改代码）

- **待办 · 区分 0 字节 `.mca` 空文件与有效区域读取失败**：本次 `452` 个 `0` 字节 `.mca` 被统一记为 `short_region_header`（`region_issues: 452`），容易让使用者误以为有 452 个区域文件损坏，而实际上 `84` 个有效文件内的 `37,859 / 37,859` 区块均读取正常。**仅登记待办，当前不修改代码。**

## 六、冻结状态与后续重点

- 本次记录完成后**继续冻结研发在 R29 功能基线**（不扩展 Forge 专项适配、不新增机器规则、不重复已有实验、不公开发布、不对外招募）。
- 后续研究重点收敛为两件事：
  1. 如何获得真实 **Fabric 1.20.1** 长期存档（含完整模组清单与明确授权）；
  2. 如何让玩家自行在本机完成只读验证，并只反馈脱敏后的结果。

相关文档：[r29-flow-walkthrough.md](r29-flow-walkthrough.md) · [inventory.md](inventory.md) · [compare.md](compare.md) · [README](../README.md)
