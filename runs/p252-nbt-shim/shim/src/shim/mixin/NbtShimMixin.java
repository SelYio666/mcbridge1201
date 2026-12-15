package shim.mixin;

import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Unique;

/**
 * p252 NBT shim: re-adds the 1.20.1 ItemStack NBT methods that 1.21.1 removed.
 *
 * The 1.20.1 methods (getOrCreateTag/getTag/hasTag) were compiled to intermediary names
 * method_7948 / method_7969 / method_7985. Old mods still call those names, so this mixin adds
 * methods with exactly those intermediary names to ItemStack (class_1799), backed by
 * DataComponents.CUSTOM_DATA.
 *
 * 1.21.1 names used (intermediary):
 *   ItemStack.method_57353()        = getComponents()   (default on DataComponentHolder)
 *   ItemStack.method_57379(type,v)  = set(type, v)
 *   DataComponents.field_49628      = CUSTOM_DATA
 *   DataComponentMap.method_57829   = get(type)
 *   CustomData.method_57456(tag)    = of(tag)         (copies its argument)
 *   CustomData.method_57461()       = copyTag()       (returns a copy)
 *   CustomData.method_57463()       = getUnsafe()     (returns the stored tag)
 */
@Mixin(targets = "net.minecraft.class_1799")
public abstract class NbtShimMixin {

    @Unique
    private net.minecraft.class_9279 shim$customData() {
        Object value = ((net.minecraft.class_1799) (Object) this)
                .method_57353().method_57829(net.minecraft.class_9334.field_49628);
        return value == null ? null : (net.minecraft.class_9279) value;
    }

    @Unique
    public net.minecraft.class_2487 method_7948() {
        net.minecraft.class_9279 custom = this.shim$customData();
        if (custom == null) {
            net.minecraft.class_2487 tag = new net.minecraft.class_2487();
            net.minecraft.class_9279 wrapped = net.minecraft.class_9279.method_57456(tag);
            // CustomData.of(CompoundTag) copies its argument, so return and store the same wrapper.
            net.minecraft.class_2487 live = wrapped.method_57463();
            ((net.minecraft.class_1799) (Object) this).method_57379(
                    net.minecraft.class_9334.field_49628, wrapped);
            return live;
        }
        return custom.method_57463();
    }

    @Unique
    public net.minecraft.class_2487 method_7969() {
        net.minecraft.class_9279 custom = this.shim$customData();
        return custom == null ? null : custom.method_57463();
    }

    @Unique
    public boolean method_7985() {
        return this.shim$customData() != null;
    }
}
