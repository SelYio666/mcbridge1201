package top.mcbridge1201;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.Opcodes;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.jar.JarEntry;
import java.util.jar.JarOutputStream;

import static org.junit.jupiter.api.Assertions.assertEquals;

class StaticSummaryTest {
    @TempDir Path temp;

    private void jar(Path path, String parent) throws IOException {
        try (var stream = new JarOutputStream(Files.newOutputStream(path))) {
            var cw = new ClassWriter(0);
            cw.visit(Opcodes.V17, Opcodes.ACC_PUBLIC, "example/Mod", null, parent, null);
            cw.visitEnd();
            stream.putNextEntry(new JarEntry("example/Mod.class"));
            stream.write(cw.toByteArray());
            stream.closeEntry();
        }
    }

    @Test void analyzeCountsOnlyExplicitCleanVerdicts() throws Exception {
        var mods = Files.createDirectory(temp.resolve("mods"));
        var target = temp.resolve("target.jar");
        jar(target, "java/lang/Object");
        jar(mods.resolve("forge.jar"), "net/minecraftforge/Example");
        jar(mods.resolve("named.jar"), "net/minecraft/world/World");
        jar(mods.resolve("broken.jar"), "net/minecraft/class_98765");
        jar(mods.resolve("dependency.jar"), "elsewhere/Required");
        jar(mods.resolve("plain.jar"), "java/lang/Object");
        var mappings = Files.writeString(temp.resolve("mappings.tiny"), "tiny\t2\t0\tofficial\tintermediary\n");
        var path = temp.resolve("plan.json");
        Main.main(new String[] {"analyze", "--mods", mods.toString(), "--client-jar", target.toString(),
                "--mappings", mappings.toString(), "--out", path.toString()});
        JsonObject summary = JsonParser.parseString(Files.readString(path)).getAsJsonObject().getAsJsonObject("summary");
        assertEquals(5, summary.get("artifacts").getAsInt());
        assertEquals(1, summary.get("cleanStatic").getAsInt());
        for (String key : new String[]{"wrongLoader", "blockedStatic", "needsDependency", "needsNamespaceIndex"}) {
            assertEquals(1, summary.get(key).getAsInt(), key);
        }
        assertEquals(0, summary.get("unknown").getAsInt());
    }
}
