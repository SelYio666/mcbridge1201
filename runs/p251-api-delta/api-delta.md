# API 家族聚类（1.21.1 目标）

输入：analyzer 输出；名字由 intermediary tiny + Mojang 1.21.1 映射合成。
排序：命中模组数 → 引用总数。

| 家族 | 命中模组 | 引用数 | 代表缺失符号（前 5） |
|---|---|---|---|
| item/nbt/components | 9 | 74 | net/minecraft/world/item/ItemStack#method_7948()Lnet/minecraft/class_2487; [missingMember]×14; net/minecraft/world/item/ItemStack#method_7969()Lnet/minecraft/class_2487; [missingMember]×11; net/minecraft/world/item/ItemStack#method_7985()Z [missingMember]×7; net/minecraft/world/item/Item#method_19264()Lnet/minecraft/class_4174; [missingMember]×4; net/minecraft/nbt/ListTag#add(Ljava/lang/Object;)Z [descMismatch]×4 |
| other/unmapped | 8 | 65 | net/minecraft/class_3193$class_3724# [missingClass]×10; net/minecraft/class_370$class_371# [missingClass]×6; net/minecraft/class_287$class_7433# [missingClass]×5; net/minecraft/commands/arguments/ComponentArgument#method_9281()Lnet/minecraft/class_2178; [descMismatch]×4; net/minecraft/world/effect/MobEffectInstance#method_5579()Lnet/minecraft/class_1291; [descMismatch]×3 |
| registry/tags/resources | 7 | 36 | net/minecraft/resources/ResourceLocation#<init>(Ljava/lang/String;)V [descMismatch]×28; net/minecraft/core/registries/BuiltInRegistries#field_41176Lnet/minecraft/class_2378; [missingMember]×8 |
| render/gui | 6 | 256 | com/mojang/blaze3d/vertex/VertexConsumer#method_1344()V [missingMember]×109; com/mojang/blaze3d/vertex/BufferBuilder#method_22912(DDD)Lnet/minecraft/class_4588; [descMismatch]×40; com/mojang/blaze3d/vertex/Tesselator#method_1349()Lnet/minecraft/class_287; [missingMember]×16; com/mojang/blaze3d/vertex/BufferBuilder#method_1328(Lnet/minecraft/class_293$class_5596;Lnet/minecraft/class_293;)V [missingMember]×16; com/mojang/blaze3d/vertex/Tesselator#method_1350()V [missingMember]×13 |
| world/entity/server | 6 | 35 | net/minecraft/world/entity/player/Player#method_6059(Lnet/minecraft/class_1291;)Z [descMismatch]×3; net/minecraft/server/network/ServerGamePacketListenerImpl#method_14367(Lnet/minecraft/class_2561;)V [missingMember]×3; net/minecraft/world/level/block/entity/BlockEntity#method_38242()Lnet/minecraft/class_2487; [descMismatch]×2; net/minecraft/world/entity/EntityDimensions#field_18067F [missingMember]×2; net/minecraft/world/entity/EntityDimensions#field_18068F [missingMember]×2 |
| network | 4 | 10 | net/minecraft/network/protocol/common/ClientboundCustomPayloadPacket#<init>(Lnet/minecraft/class_2960;Lnet/minecraft/class_2540;)V [descMismatch]×2; net/minecraft/network/chat/Component$Serializer#method_10877(Ljava/lang/String;)Lnet/minecraft/class_5250; [descMismatch]×2; net/minecraft/network/chat/Component$Serializer#method_10867(Lnet/minecraft/class_2561;)Ljava/lang/String; [descMismatch]×2; net/minecraft/network/chat/ComponentContents#field_39004Lnet/minecraft/class_7417; [missingMember]×1; net/minecraft/network/protocol/game/ClientboundBlockEntityDataPacket#method_39026(Lnet/minecraft/class_2586;Ljava/util/function/Function;)Lnet/minecraft/class_2622; [descMismatch]×1 |
| data-driven | 1 | 13 | net/minecraft/advancements/critereon/MinMaxBounds#method_9038()Ljava/lang/Number; [missingMember]×4; net/minecraft/advancements/critereon/LocationPredicate#field_9685Lnet/minecraft/class_2090; [missingMember]×2; net/minecraft/advancements/critereon/MinMaxBounds#method_9042()Ljava/lang/Number; [missingMember]×2; net/minecraft/advancements/critereon/ItemPredicate#field_9640Lnet/minecraft/class_2073; [missingMember]×1; net/minecraft/advancements/Advancement$Builder#method_698()Lcom/google/gson/JsonObject; [missingMember]×1 |

## 各模组命中（missingClass + missingMember + descMismatch）

| mod | 判定 | 家族分布 |
|---|---|---|
| appleskin | blocked_static | render/gui=12, item/nbt/components=5, other/unmapped=4, network=2, registry/tags/resources=1, world/entity/server=1 |
| balm | blocked_static | item/nbt/components=4, render/gui=2, world/entity/server=1, registry/tags/resources=1, network=1 |
| entityculling | blocked_static | render/gui=14, other/unmapped=4, item/nbt/components=4, network=2, registry/tags/resources=1 |
| fabric-language-kotlin | blocked_static |  |
| fallingtree | blocked_static | item/nbt/components=5, other/unmapped=4, registry/tags/resources=2 |
| immediatelyfast | blocked_static | render/gui=14, other/unmapped=12, registry/tags/resources=1 |
| ironchests | blocked_static | item/nbt/components=12, data-driven=8, world/entity/server=7, other/unmapped=6, render/gui=3, network=3, registry/tags/resources=1 |
| lithium | blocked_static | world/entity/server=11, item/nbt/components=2, other/unmapped=1 |
| modmenu | blocked_static | render/gui=15, other/unmapped=4, item/nbt/components=3, world/entity/server=2, registry/tags/resources=1 |
| trashslot | blocked_static | item/nbt/components=2 |
| veinminer | blocked_static | other/unmapped=1, item/nbt/components=1, world/entity/server=1 |

## 说明

- missingApiClass 是 Fabric API 类缺失（本次未传 --api，属预期噪声，不参与主表）；
- 引用数来自静态字节码扫描，是排序依据，不是运行时命中次数；
- 详细数据见同名 JSON。
