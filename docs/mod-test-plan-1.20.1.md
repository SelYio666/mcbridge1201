# MCBridge 1.20.1 模组代表性测试规划

## 目标

本计划用于回答一个范围明确的问题。

> 在来源为 Minecraft 1.20.1 的前提下，转换后的常见 Fabric、Forge 或 NeoForge 模组，是否覆盖了大多数普通模组技术类型。

结论必须按加载器和目标版本分别给出。Fabric、Forge、NeoForge 不合并统计。

## 当前边界

当前主路线是 Fabric 1.20.1 到 Fabric 1.21.1。仓库已有 5 个 Fabric 和 5 个 Forge 工程样本，但 Forge 样本在当前 Fabric 目标矩阵中会得到 `wrong_loader`。这验证了加载器门禁，不能证明 Forge 模组已经完成迁移。

因此本计划包含三条车道。

| 车道 | 当前状态 | 结论范围 |
|---|---|---|
| Fabric 1.20.1 到 Fabric 1.21.1 | 可立即执行 | Fabric 普通模组的代表性结论 |
| Forge 1.20.1 到 Forge 目标版本 | 需要目标档案 | Forge 模组的代表性结论 |
| NeoForge 1.20.1 到 NeoForge 目标版本 | 需要目标档案 | NeoForge 模组的代表性结论 |

机器可读清单位于 `manifests/mod-test-matrix-1.20.1.json`。

## 样本分层

每条已启用的加载器车道建议至少执行 24 个模组。高风险类别至少保留 3 个相互独立的样本。

| 类别 | 需要覆盖的行为 | P0 目标数量 |
|---|---|---:|
| 基础注册与内容 | 物品、方块、配方、标签、战利品表 | 3 |
| 容器与持久化 | BlockEntity、菜单、槽位、NBT、重启 | 3 |
| 网络与同步 | 自定义包、客户端回包、多人隔离 | 3 |
| Mixin 与访问权限 | Mixin、Accessor、Invoker、Access Widener、AT | 3 |
| 世界生成 | 生物群系、结构、区块、远距离加载 | 3 |
| 实体与 AI | 注册、渲染、AI、Tick、保存 | 3 |
| 客户端渲染 | 模型、HUD、RenderLayer、顶点缓冲、地图 | 3 |
| 机器与自动化 | 能量、流体、物流、长时间 Tick | 3 |
| 库与可选依赖 | API、配置、Capability、跨加载器库 | 3 |
| 极端边界 | Coremod、Shader、Native、超大 Mixin 集合 | 单独报告 |

## 当前清单

## 候选清单概览

下面的项目名用于解析阶段。执行前必须把 `version_constraint` 解析成固定的版本 ID、文件名、下载地址和 SHA-256，并写入 `manifests/mod-test-lock-1.20.1.json`。未固定版本的条目不能执行。

### Fabric 1.20.1 到 Fabric 1.21.1

| 项目 | 类别 | 优先级 | 当前状态 |
|---|---|---|---|
| `ironchests` | container_persistence | P0 | ready |
| `lithium` | mixin_optimization | P0 | ready |
| `appleskin` | client_hud | P1 | ready |
| `modmenu` | client_gui_config | P1 | ready |
| `trashslot` | network_container | P0 | ready |
| `cloth-config` | library_config_gui | P0 | to_resolve |
| `immediatelyfast` | render_optimization | P0 | to_resolve |
| `entityculling` | render_mixin | P1 | to_resolve |
| `trinkets` | slot_api_network | P0 | to_resolve |
| `terralith` | worldgen_data | P0 | to_resolve |
| `origins` | data_network_ability | P1 | to_resolve |
| `sodium` | render_core | P0 | known_high_risk |
| `iris` | shader_render | P1 | to_resolve |
| `fabric-api` | library_api | P0 | to_resolve |
| `architectury-api` | cross_loader_library | P1 | to_resolve |
| `cardinal-components-api` | data_component_network | P0 | to_resolve |
| `farmers-delight-refabricated` | content_recipe_blockentity | P1 | to_resolve |
| `tech-reborn` | machine_energy_network | P0 | to_resolve |
| `modern-industrialization` | machine_multiblock | P1 | to_resolve |
| `yungs-better-dungeons` | worldgen_structure | P1 | to_resolve |
| `betterend` | worldgen_dimension_render | P1 | to_resolve |
| `friends-and-foes` | entity_ai_render | P1 | to_resolve |
| `voicechat` | network_audio | P1 | to_resolve |
| `xaeros-minimap` | client_map_gui | P1 | to_resolve |

### Forge 1.20.1 到 Forge 目标版本

| 项目 | 类别 | 优先级 | 当前状态 |
|---|---|---|---|
| `jei` | recipe_gui_network | P0 | blocked_until_target_profile |
| `journeymap` | client_map_render | P1 | blocked_until_target_profile |
| `curios` | capability_slot_network | P0 | blocked_until_target_profile |
| `patchouli` | data_book_gui | P1 | blocked_until_target_profile |
| `create` | large_automation_mixin | P0 | blocked_until_target_profile |
| `mekanism` | machine_energy_network | P0 | to_resolve |
| `ae2` | storage_network_capability | P0 | to_resolve |
| `sophisticated-backpacks` | container_capability_gui | P0 | to_resolve |
| `alexsmobs` | entity_ai_data | P1 | to_resolve |
| `rubidium` | render_core_shader | P0 | to_resolve |
| `farmers-delight` | content_recipe_blockentity | P1 | to_resolve |
| `immersive-engineering` | machine_multiblock_energy | P0 | to_resolve |
| `botania` | content_network_render | P1 | to_resolve |
| `waystones` | network_gui_persistence | P1 | to_resolve |
| `ferritecore` | mixin_optimization | P1 | to_resolve |
| `modernfix` | mixin_optimization | P0 | to_resolve |
| `kubejs` | scripting_event_bus | P0 | to_resolve |
| `pneumaticcraft-repressurized` | machine_network_gui | P1 | to_resolve |
| `thermal-series` | machine_energy_fluid | P1 | to_resolve |
| `embeddium` | render_core | P0 | to_resolve |
| `oculus` | shader_render | P1 | to_resolve |
| `ice-and-fire` | entity_ai_render | P1 | to_resolve |
| `sophisticated-storage` | container_capability_gui | P1 | to_resolve |
| `createaddition` | integration_machine_energy | P1 | to_resolve |

### NeoForge 1.20.1 到 NeoForge 目标版本

| 项目 | 类别 | 优先级 | 当前状态 |
|---|---|---|---|
| `jei` | recipe_gui_network | P1 | requires_neoforge_target_profile |
| `create` | large_automation_mixin | P0 | requires_neoforge_target_profile |
| `mekanism` | machine_energy_network | P1 | requires_neoforge_target_profile |

### Fabric 车道

已有样本包括 Iron Chests、Lithium、AppleSkin、Mod Menu 和 TrashSlot。

规划补充 Cloth Config、ImmediatelyFast、EntityCulling、Trinkets、Terralith、Origins、Sodium 和 Iris。Sodium、Iris、ImmediatelyFast 需要独立记录渲染边界，不能用普通 GUI 或内容模组的通过结果替代。

### Forge 车道

已有样本包括 JEI、JourneyMap、Curios、Patchouli 和 Create。

规划补充 Mekanism、Applied Energistics 2、Sophisticated Backpacks、Alex's Mobs，以及 Embeddium 或 Oculus。Forge 样本必须在 Forge 目标档案准备好后执行。

### NeoForge 车道

先使用 JEI、Create 和 Mekanism 建立最小代表集。目标档案、依赖解析和基础启动闭环完成后，再扩充到 24 个样本。

## 每个模组的测试阶段

### 静态分析

记录缺失类、缺失成员、描述符变化、Mixin 目标失效、注册表变化、网络 API 变化和未分类问题。

### 转换

检查输出 JAR、转换日志、依赖清单和目标身份。转换器遇到未分类错误时停止该模组，不允许弱模型自行修改规则。

### 启动

客户端需要到达标题界面。专用服务端需要到达 `Done`。两者都要检查 LinkageError、Mixin 错误、重复注册和依赖缺失。

### 功能契约

每个模组至少执行一个与类别对应的固定动作。例如容器模组需要取放物品并验证 NBT，网络模组需要验证客户端服务端往返，世界生成模组需要用固定种子定位目标内容，渲染模组需要保存截图和日志。

### 保存与重启

包含容器、机器、实体、能力、世界生成状态或玩家状态的模组必须完全退出进程后重新启动，并验证状态恢复。

### 压力测试

机器、优化、区块、渲染和网络模组使用固定时长压力测试。首轮建议 30 分钟，失败时保留完整日志和最后一张截图。

## 通过标准

单个模组只有满足以下条件才计为 `passed`。

1. 静态阶段完成。
2. 转换阶段完成。
3. 需要服务端的模组到达 `Done`。
4. 需要客户端的模组到达标题界面并进入测试世界。
5. 类别功能契约通过。
6. 需要持久化的模组通过保存和重启。
7. 网络模组通过客户端服务端同步。
8. 没有未解释的错误日志。

以下状态单独统计，不计入普通模组通过率。

- `blocked_static`
- `wrong_loader`
- `known_high_risk`
- `requires_target_profile`
- `environment_blocked`
- `dependency_unresolved`

## 形成广泛结论的门槛

当某条加载器车道满足以下条件后，才可以使用“大多数普通模组可行”这类表述。

- 至少 24 个分层样本完成测试。
- 每个 P0 类别至少有 3 个独立样本。
- 普通注册、容器、网络、世界生成、实体和 GUI 类别没有未解释失败。
- 通过率达到 90% 或更高。
- 剩余失败集中在已定义边界，并且每个边界都有复现证据。
- 至少 3 个不同类型的整合包完成启动、进世界、保存和重启。

## 弱模型执行约束

弱模型只执行清单中的命令和固定测试步骤。

- 不修改转换规则。
- 不修改源代码。
- 不把标题界面启动当作功能通过。
- 不把 `wrong_loader` 当作转换失败。
- 不删除失败日志。
- 不覆盖已有证据目录。
- 每个阶段都写入结构化结果。
- 失败后只允许按清单重试。

主模型负责选择样本、解释失败、修改规则和生成最终结论。

## 本机结论边界

本机的多客户端和合成延迟测试可以覆盖大量同步逻辑。真实跨机器网络、不同 GPU、不同操作系统和原生库依赖仍需要单独标记。渲染内核、Shader、Coremod 和 Native 模组不能由普通模组的通过结果代替。
