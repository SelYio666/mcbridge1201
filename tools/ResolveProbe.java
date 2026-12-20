import java.lang.reflect.Proxy;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import net.fabricmc.api.EnvType;
import net.fabricmc.loader.impl.FabricLoaderImpl;
import net.fabricmc.loader.impl.discovery.*;
import net.fabricmc.loader.impl.game.GameProvider;
import net.fabricmc.loader.impl.launch.FabricLauncher;
import net.fabricmc.loader.impl.launch.FabricLauncherBase;
import net.fabricmc.loader.impl.metadata.*;

public final class ResolveProbe {
    static <T> T port(Class<T> t,Map<String,Object> map) {
        return t.cast(Proxy.newProxyInstance(t.getClassLoader(),new Class<?>[]{t},(obj,method,args)->{
            String name=method.getName();
            if (map.containsKey(name)) return map.get(name);
            throw new UnsupportedOperationException(name);
        }));
    }
    public static void main(String[] args) throws Exception {
        Path lab=Path.of("").toRealPath(), dir=Path.of(args[0]).toRealPath();
        Path loader=Path.of(FabricLoaderImpl.class.getProtectionDomain().getCodeSource().getLocation().toURI()).toRealPath();
        String game=args[1];
        if (!loader.getFileName().toString().equals("fabric-loader-"+args[2]+".jar")) throw new IllegalStateException("loader");
        List<String> inputs=Files.readAllLines(Path.of(args[3]),StandardCharsets.UTF_8);
        if (Runtime.version().feature() != 21) throw new IllegalStateException("JDK 21 required");
        List<Path> jars=new ArrayList<>();
        for(String name:inputs) {
            Path p=dir.resolve(name).toRealPath();
            if (!p.getParent().equals(dir) || !name.toLowerCase(Locale.ROOT).endsWith(".jar"))
                throw new IllegalArgumentException("input path");
            jars.add(p);
        }
        for(String s:System.getProperty("java.class.path").split(java.io.File.pathSeparator)) {
            Path x=Path.of(s).toRealPath();
            if (x.startsWith(dir)||(!x.equals(loader)&&!x.startsWith(lab.resolve("classes"))&&!x.startsWith(lab.resolve("lib")))) throw new IllegalStateException("unsafe classpath");
        }
        var launch=FabricLauncherBase.class.getDeclaredMethod("setLauncher",FabricLauncher.class);
        launch.setAccessible(true);
        launch.invoke(null,port(FabricLauncher.class,Map.of("getEnvironmentType",EnvType.CLIENT,"isDevelopment",false)));
        var app=FabricLoaderImpl.INSTANCE;
        var metadata=new BuiltinModMetadata.Builder("minecraft",game).setName("Minecraft").build();
        var mc=new GameProvider.BuiltinMod(List.of(lab),metadata);
        app.setGameProvider(port(GameProvider.class,Map.of("getLaunchDirectory",lab,"getBuiltinMods",List.of(mc),"getGameId","minecraft","getGameName","Minecraft","getNormalizedGameVersion",game)));
        var discover=new ModDiscoverer(new VersionOverrides(),new DependencyOverrides(lab.resolve("empty-config")));
        Class<?> finder=Class.forName("net.fabricmc.loader.impl.discovery.ModCandidateFinder");
        Class<?> sink=Class.forName(finder.getName()+"$ModCandidateConsumer");
        var accept=sink.getMethod("accept",Path.class,boolean.class);
        accept.setAccessible(true);
        Object hook=Proxy.newProxyInstance(finder.getClassLoader(),new Class<?>[]{finder},(p,m,a)->{
            if(!m.getName().equals("findCandidates")) throw new UnsupportedOperationException(m.getName());
            accept.invoke(a[0],loader,false);
            for(Path jar:jars)accept.invoke(a[0],jar,false);
            return null;
        });
        ModDiscoverer.class.getMethod("addCandidateFinder",finder).invoke(discover,hook);
        var disabled=new HashMap<String,Set<ModCandidateImpl>>();
        var candidates=discover.discoverMods(app,disabled);
        // Write a private file, never parse untrusted metadata echoed in console logs.
        var rows = new ArrayList<String>();
        rows.add("counts\t"+jars.size()+"\t"+candidates.size()+"\t"+disabled.size()+"\t"+discover.getNonFabricMods().size());
        try {
            var selected = ModResolver.resolve(candidates,EnvType.CLIENT,disabled);
            var active = Collections.newSetFromMap(new IdentityHashMap<ModCandidateImpl, Boolean>());
            active.addAll(selected);
            for (var c : selected) {
                rows.add("chosen\t"+encode(c.getId())+"\t"+encode(c.getVersion().getFriendlyString())
                        +"\t"+encode(String.join(",", c.getProvides())));
            }
            for (var c : candidates) {
                if (!active.contains(c) && c.isRoot() && !c.isBuiltin()) {
                    rows.add("unused\t"+encode(c.getId())+"\t"+encode(c.getVersion().getFriendlyString()));
                }
            }
            rows.add("resolved");
        } catch (ModResolutionException rejected) {
            if (!rejected.getMessage().startsWith("Some of your mods are incompatible")) throw rejected;
            rows.add("blocked\t"+encode(rejected.getMessage()));
        }
        Files.write(lab.resolve("selection.tsv"),rows,StandardCharsets.UTF_8,StandardOpenOption.CREATE_NEW);
    }
    private static String encode(String text) {
        return Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }
}
