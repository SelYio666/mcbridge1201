package probe;

import net.fabricmc.api.ClientModInitializer;
import net.minecraft.class_1799;
import net.minecraft.class_1802;
import net.minecraft.class_2487;

/** Compiled against 1.20.1 intermediary on purpose: it calls the removed NBT methods like an old mod. */
public class ProbeClient implements ClientModInitializer {
    @Override
    public void onInitializeClient() {
        try {
            net.minecraft.class_1799 stack = new net.minecraft.class_1799(net.minecraft.class_1802.field_20391);
            net.minecraft.class_2487 tag = stack.method_7948();
            boolean has = stack.method_7985();
            net.minecraft.class_2487 again = stack.method_7969();
            tag.method_10582("probe", "ok");
            boolean verified = again != null && "ok".equals(again.method_10558("probe"));
            System.out.println("P251PROBE OK hasTag=" + has + " sameTag=" + (again == tag)
                    + " value=" + verified + " repr=" + tag);
            net.minecraft.class_1799 fresh = new net.minecraft.class_1799(net.minecraft.class_1802.field_20391);
            System.out.println("P251PROBE FRESH hasTag=" + fresh.method_7985()
                    + " getTag=" + fresh.method_7969());
        } catch (Throwable t) {
            System.out.println("P251PROBE FAIL " + t.getClass().getName() + ": " + t.getMessage());
        }
    }
}
