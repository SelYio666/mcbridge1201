package probe;

import net.fabricmc.api.ClientModInitializer;
import net.minecraft.class_1799;
import net.minecraft.class_1802;
import net.minecraft.class_2073;
import net.minecraft.class_2487;

/** Compiled against 1.20.1 intermediary: calls two removed-symbol families like an old mod. */
public class CombinedProbe implements ClientModInitializer {
    @Override
    public void onInitializeClient() {
        try {
            net.minecraft.class_1799 stack = new net.minecraft.class_1799(net.minecraft.class_1802.field_20391);
            net.minecraft.class_2487 tag = stack.method_7948();
            boolean has = stack.method_7985();
            net.minecraft.class_2487 again = stack.method_7969();
            tag.method_10582("probe", "ok");
            boolean value = again != null && "ok".equals(again.method_10558("probe"));
            System.out.println("P272 NBT OK hasTag=" + has + " sameTag=" + (again == tag)
                    + " value=" + value + " repr=" + tag);
        } catch (Throwable t) {
            System.out.println("P272 NBT FAIL " + t.getClass().getName() + ": " + t.getMessage());
        }
        try {
            net.minecraft.class_2073 any = net.minecraft.class_2073.field_9640;
            System.out.println("P272 ANY OK nonNull=" + (any != null) + " " + any);
        } catch (Throwable t) {
            System.out.println("P272 ANY FAIL " + t.getClass().getName() + ": " + t.getMessage());
        }
        System.out.println("P272 DONE");
    }
}
