package top.mcbridge1201.shim.mixin;

import net.minecraft.class_2487;
import net.minecraft.class_9279;
import net.minecraft.class_9334;

import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.Unique;

/**
 * Runtime shim for the 1.20.1 ItemStack NBT methods removed in 1.21.1:
 * getOrCreateTag (method_7948), getTag (method_7969), hasTag (method_7985).
 *
 * Old mods call these intermediary names directly; the mixin adds methods with exactly those
 * names to class_1799 (ItemStack) and backs them with DataComponents.CUSTOM_DATA
 * (class_9334.field_49628). Semantics: CustomData.of copies its argument, so the live tag is
 * CustomData.getUnsafe() (method_57463), not copyTag() (method_57461).
 *
 * Proven by the A/B probe in p252/p272; see docs in compat-shim and tools/build_compat_shim.py.
 */
@Mixin(targets = "net.minecraft.class_1799")
public abstract class NbtItemStackShimMixin {

    @Unique
    private net.minecraft.class_9279 mcbridge$customData() {
        Object value = ((net.minecraft.class_1799) (Object) this)
                .method_57353().method_57829(net.minecraft.class_9334.field_49628);
        return value == null ? null : (net.minecraft.class_9279) value;
    }

    @Unique
    public net.minecraft.class_2487 method_7948() {
        net.minecraft.class_9279 custom = this.mcbridge$customData();
        if (custom == null) {
            net.minecraft.class_2487 tag = new net.minecraft.class_2487();
            net.minecraft.class_9279 wrapped = net.minecraft.class_9279.method_57456(tag);
            net.minecraft.class_2487 live = wrapped.method_57463();
            ((net.minecraft.class_1799) (Object) this).method_57379(
                    net.minecraft.class_9334.field_49628, wrapped);
            return live;
        }
        return custom.method_57463();
    }

    @Unique
    public net.minecraft.class_2487 method_7969() {
        net.minecraft.class_9279 custom = this.mcbridge$customData();
        return custom == null ? null : custom.method_57463();
    }

    @Unique
    public boolean method_7985() {
        return this.mcbridge$customData() != null;
    }
}
