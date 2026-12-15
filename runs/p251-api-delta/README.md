# p251 — P0 数据：11 个 1.20.1 Fabric 模组的 API 家族聚类

日期：2026-12-16。目标：按上一条分析里说的，先拿真实模组跑 analyzer，看**哪个 API 家族最值得做垫片**。

## 做法

1. 从本地 `work/corpus*` 挑出 11 个 1.20.1 Fabric 模组（appleskin、balm 1.20.1、ironchests、
   lithium、modmenu、trashslot、fallingtrees、entityculling、fabric-language-kotlin、immediatelyfast
   1.20.4、veinminer）；
2. 用仓库自带的 analyzer（`mcbridge1201 analyze`，目标 1.21.1、加载器 fabric，未传 `--api`）批量分析 →
   `samples.json`；
3. `tools/api_delta.py` 把 `missingClass / missingMember / descMismatch` 按 API 家族聚类：
   - 名字由 **intermediary tiny（1.21.1）+ Mojang client mappings（1.21.1）** 合成；
   - 排序：命中模组数 → 引用总数。

## 结果（`api-delta.md`）

| 家族 | 命中模组 | 引用数 | 代表缺失符号 |
|---|---|---|---|
| **item/nbt/components** | **9** | 74 | `ItemStack#method_7948()LCompoundTag` ×14、`method_7969()LCompoundTag` ×11、`method_7985()Z` ×7、`Item#method_19264()L…` ×4、`ListTag#add` 描述符 ×4 |
| **render/gui** | 6 | **256** | `VertexConsumer#method_1344()V` ×109、`BufferBuilder#method_22912(DDD…)` 描述符 ×40、`Tesselator#method_1349()L…` ×16 |
| registry/tags/resources | 7 | 36 | `ResourceLocation#<init>(String)` 描述符 ×28、`BuiltInRegistries.field_41176` ×8 |
| other/unmapped | 8 | 65 | `class_3193$class_3724` 等未映射类 |
| world/entity/server | 6 | 35 | `EntityDimensions` 字段、`BlockEntity` NBT 方法签名变化 |
| network | 4 | 10 | `ClientboundCustomPayloadPacket` 构造、`Component.Serializer` 签名 |
| data-driven | 1 | 13 | `MinMaxBounds`/`ItemPredicate.field_9640`（= ANY 常量） |

`missingApiClass`（Fabric API 类）本次未传 `--api`，按设计剔除，不参与主表。

## 对“做兼容”的含义

1. **物品 NBT→组件是覆盖面最大的垫片**：9/11 个模组都碰它，且缺的是同一批 `getOrCreateTag` 类方法；
   值得第一个做，做出来立即覆盖绝大多数 1.20.1 模组。
2. **render/gui 引用数最大（256）但只有 6 个模组命中**，且集中在渲染/UI 库（appleskin 内嵌 cloth-config、
   immediatelyfast、modmenu）；适合做“旧签名→新签名”的转发层，不适合做渲染内核兼容（Sodium 类仍不做）。
3. **`ResourceLocation(String)` 构造**（28 次）和 `BuiltInRegistries` 字段（8 次）是注册/标签域的最大单点，
   几行垫片就能消掉。
4. **network 只有 4 个模组、10 次引用**——优先级可以往后放。

## 边界（如实）

- 11 个样本是工程语料（含库模组、有嵌套 jar），**不是统计抽样**；
- analyzer 数的是静态引用数，不是运行时命中次数；
- 全部样本的判定都是 `blocked_static`（未转换的 1.20.1 原 jar，符合预期）；
- 这次没写任何垫片/规则，只是给出了优先级数据。

## 复现

```text
mcbridge1201 analyze --mods work/tmp/p251-mods \
  --client-jar work/cb/data/jars/client-1.21.1-intermediary.jar \
  --mappings work/target/intermediary-1.21.1-v2.jar \
  --target 1.21.1 --target-loader fabric --out runs/p251-api-delta/samples.json

python tools/api_delta.py --plan runs/p251-api-delta/samples.json \
  --tiny work/target/intermediary-1.21.1-v2.jar \
  --mojmap work/target/client-1.21.1-mappings.txt \
  --out runs/p251-api-delta/api-delta.md --json runs/p251-api-delta/api-delta.json
```
