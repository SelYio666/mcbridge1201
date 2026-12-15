# p252 — 第一个运行时垫片：ItemStack 的 1.20.1 NBT 方法

日期：2026-12-16。p251 的数据显示 item/nbt/components 命中 9/11 个模组，本回合按那个优先级做了
第一个**运行时兼容垫片**，并用 A/B 启动证明它有效。

## 做法

- **探针** `probe/`：按 1.20.1 intermediary 编译（模拟旧模组），调用
  `ItemStack.method_7948()`（getOrCreateTag）、`method_7969()`（getTag）、`method_7985()`（hasTag）；
- **垫片** `shim/`：一个 1.21.1 Fabric 模组，用 `@Mixin(targets = "net.minecraft.class_1799")`
  往 ItemStack 上加回这三个**同名 intermediary 方法**，语义用新组件实现（下表的映射都是先由
  `intermediary` + `Mojang 1.21.1` 映射表定位、再用 `javap` 核对过描述符的）；
- 客户端：本仓库启动器新建的 1.21.1 Fabric 环境。

| 1.20.1 方法 | intermediary | 1.21.1 实现 |
|---|---|---|
| `getOrCreateTag()` | method_7948 | 读/建 `DataComponents.CUSTOM_DATA`（`field_49628`），返回 `CustomData.getUnsafe()`（method_57463） |
| `getTag()` | method_7969 | 有则返回同一 live tag，无则 null |
| `hasTag()` | method_7985 | CUSTOM_DATA 是否存在 |
| 新 API | — | `ItemStack.getComponents()`=method_57353（接口默认方法）、`set`=method_57379、`CustomData.of`=method_57456、`getUnsafe`=method_57463、`copyTag`=method_57461 |

## 结果（`result.json`，日志 `A/B-latest.log`）

```text
A（仅探针）  P251PROBE FAIL java.lang.NoSuchMethodError:
             'net.minecraft.class_2487 net.minecraft.class_1799.method_7948()'
B（探针+垫片）P251PROBE OK hasTag=true sameTag=true value=true repr={probe:"ok"}
             P251PROBE FRESH hasTag=false getTag=null
```

- A 证明：旧模组在 1.21.1 上就死在 `method_7948` 这种被删方法上；
- B 证明：垫片加回方法后，旧调用能链接，`getOrCreateTag → putString → getTag.getString` 读到同一份数据，
  没写过 NBT 的新物品 `hasTag=false`、`getTag=null`。

## 过程中踩到的坑（都记下来）

1. `CustomData.of(CompoundTag)` **会拷贝**参数——必须把包装后内部的 live tag 返回给旧代码，
   否则写原对象不会落到组件上；
2. `CustomData.getUnsafe()`（method_57463）是 live 视图，`copyTag()`（method_57461）不是——
   一开始用错，`sameTag=false`；
3. `ItemStack.method_58658` 是 `getPrototype()`，不是 `getComponents()`；真正的
   `getComponents()` 是 DataComponentHolder 的默认方法 method_57353；
4. 这一版 intermediary client jar 的方法体被剥掉了，`javap -c` 看不到实现，只能靠行为验证；
5. 映射表按“名字”匹配在重载上会撞车（例如 `putString` 查成 method_10581，实际 method_10582），
   必须按描述符核对。

## 边界（如实）

- 只覆盖 `ItemStack` 的三个 NBT 方法，**只处理自定义数据**：旧模组把原版语义塞进 NBT
  （如 `display.Name`、`Enchantments`）在 1.21.1 里不会变成名称/附魔组件，仍不生效；
- 空物品上 `getOrCreateTag()` 会创建空 tag（1.20.1 对空物品返回 null）——为简化语义，未复刻；
- 未验证写入后原版/其他模组（如物品渲染、存档）是否正确读到，只验证了同进程往返；
- 没有把垫片接入转换管线/启动器；现在是独立探针，下一步才是把垫片打包进“转换后可加载”的流程；
- `shim` 用 `@Unique` 加公开方法，未做与其他模组同时注册同名方法的冲突处理。

## 复现

```text
py -3.12 runs/p252-nbt-shim/probe.py
```

脚本会编译两个 mod、建隔离游戏根（`work/shimtest`）、跑 A/B 并写回 `result.json`。
