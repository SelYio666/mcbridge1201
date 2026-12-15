# p272 — 合并垫片：ItemPredicate.ANY + ItemStack NBT 方法

日期：2026-12-16。把两个运行时垫片合进同一个 Fabric 模组 `mcbridge-compat-shim`：
- compat 分支 p253 的 `ItemPredicate.ANY` 静态字段；
- 本鱼 p252 的 ItemStack NBT 方法（getOrCreateTag/getTag/hasTag）。

## 改动

- 新增 `compat-shim/src/java/top/mcbridge1201/shim/mixin/NbtItemStackShimMixin.java`；
- `mcbridge-compat-shim.mixins.json` 的 `mixins` 列表加入 `NbtItemStackShimMixin`；
- `fabric.mod.json` 版本升到 0.2.0，描述补上 NBT 方法；
- 用 `tools/build_compat_shim.py` 编译（stub = 1.21.1 intermediary client jar，lib = sponge-mixin）。

## A/B（一个探针，两种旧符号，客户端 1.21.1 Fabric）

探针按 1.20.1 intermediary 编译，先调 `ItemStack.method_7948/7969/7985`，再读
`ItemPredicate.field_9640`（1.20.1 ANY），各自 try/catch 后输出 `P272 DONE`。

```text
A（仅探针）
  P272 NBT FAIL java.lang.NoSuchMethodError: 'net.minecraft.class_2487 net.minecraft.class_1799.method_7948()'
  P272 ANY FAIL java.lang.NoSuchFieldError: ... class_2073 ... field_9640
  P272 DONE
B（探针 + mcbridge-compat-shim-0.2.0.jar）
  P272 NBT OK hasTag=true sameTag=true value=true repr={probe:"ok"}
  P272 ANY OK nonNull=true class_2073[items=Optional.empty, count=class_2100[...], components=[], subPredicates={}]
  P272 DONE
```

- 两类缺失符号在没有垫片时各自抛自己的错误（NBT 是方法、ANY 是字段），没有被对方掩盖；
- 装上合并垫片后，NBT 往返正确、ANY 非空且是空谓词形状；
- 完整日志：`A-latest.log` / `B-latest.log`，结构化结果 `result.json`。

## 复现

```text
py -3.12 runs/p272-combined-shim/probe.py
```

脚本会用 `tools/build_compat_shim.py` 重编 0.2.0 jar，再在 `work/shimtest` 里跑 A/B。

## 边界（如实）

- 这一轮验证的是**方法/字段链接 + 最小语义**，不是真实模组在合并垫片下的完整运行；p253 的
  ironchests 服务器 A/B 仍基于 0.1.0 的字段垫片（字段逻辑未改）；
- NBT 语义边界沿用 p252：只处理 CUSTOM_DATA，原版 NBT 语义（display/Enchantments）不转换；
- 未做与其他模组同名方法的冲突处理；
- 没把垫片自动接进转换/启动流程——目前仍需要把 jar 手动放到 1.21.1 实例的 mods/ 下。
