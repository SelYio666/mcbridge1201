package top.mcbridge1201;

import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import top.mcbridge1201.analyze.Analyzer;
import top.mcbridge1201.index.IndexBuilder;
import top.mcbridge1201.index.TargetIndex;
import top.mcbridge1201.index.TinyMappings;
import top.mcbridge1201.profile.TargetProfile;
import top.mcbridge1201.scan.ArtifactScanner;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.stream.Stream;
import java.util.zip.ZipFile;

/**
 * P0 CLI: environment report and static cross-version damage analysis.
 * The plan/evidence JSON is the authoritative record; console output is a summary.
 */
public final class Main {
    static final String VERSION = "0.1.0";

    public static void main(String[] args) throws Exception {
        if (args.length == 0) {
            usage();
            System.exit(2);
        }
        switch (args[0]) {
            case "doctor" -> doctor(args);
            case "analyze" -> analyze(args);
            case "index-info" -> indexInfo(args);
            case "remap-jar" -> remapJar(args);
            case "profile-check" -> profileCheck(args);
            case "patch" -> patchJar(args);
            case "patch-readonly" -> patchReadOnly(args);
            case "refs" -> dumpRefs(args);
            default -> {
                usage();
                System.exit(2);
            }
        }
    }

    private static void usage() {
        System.err.println("""
                mcbridge1201 0.1.0
                  doctor   [--json <file>]
                  analyze  --mods <dir> --client-jar <1.21.1 client.jar> --mappings <intermediary-1.21.1 tiny>
                           --api <jar> [--api <jar> ...] --target <version> [--target-loader fabric]
                           --out <plan.json> [--markdown <file>]
                  index-info --client-jar <jar> --mappings <tiny> --api <jar> [...]
                  remap-jar --in <obf.jar> --out <intermediary.jar> --mappings <tiny|mappings.jar>
                  profile-check --profile <targets/fabric-1.21.1.json>
                           [--rules <json> ... | --rules-from-profile] [--bridge-dir <dir> ...]
                           [--root <repo root>] [--client-jar <jar>] [--mappings <tiny>]
                           [--api <jar> ...] [--lib <jar> ...] [--allow-missing-indices] [--no-hash]
                           [--strict] [--json <file>]
                  patch    --in <jar> --out <jar> --rules <json> [--rules <json> ...]
                           [--profile <targets/fabric-1.21.1.json> [--rules-from-profile] [--root <dir>]]
                           [--client-jar <1.21.1 client.jar> --mappings <intermediary tiny>]
                           [--bridge-dir <javac output dir> ...]
                """);
    }

    private static Map<String, List<String>> flags(String[] args, int from) {
        Map<String, List<String>> m = new LinkedHashMap<>();
        for (int i = from; i < args.length; i++) {
            if (!args[i].startsWith("--")) continue;
            String k = args[i].substring(2);
            List<String> vals = m.computeIfAbsent(k, x -> new ArrayList<>());
            while (i + 1 < args.length && !args[i + 1].startsWith("--")) vals.add(args[++i]);
            m.put(k, vals);
        }
        return m;
    }

    private static String one(Map<String, List<String>> f, String k, String def) {
        List<String> v = f.get(k);
        return v == null || v.isEmpty() ? def : v.get(0);
    }

    private static void doctor(String[] args) throws IOException {
        Map<String, List<String>> f = flags(args, 1);
        JsonObject o = new JsonObject();
        o.addProperty("tool", "mcbridge1201");
        o.addProperty("toolVersion", VERSION);
        o.addProperty("generatedAt", now());
        o.addProperty("os", System.getProperty("os.name") + " " + System.getProperty("os.version"));
        o.addProperty("arch", System.getProperty("os.arch"));
        o.addProperty("javaVersion", System.getProperty("java.version"));
        o.addProperty("javaVendor", System.getProperty("java.vendor"));
        o.addProperty("javaHome", System.getProperty("java.home"));
        o.addProperty("fileEncoding", System.getProperty("file.encoding"));
        o.addProperty("cpus", Runtime.getRuntime().availableProcessors());
        o.addProperty("maxHeapBytes", Runtime.getRuntime().maxMemory());
        o.addProperty("prefix", "no GUI/client launch is attempted by this tool; it reports only");
        String out = one(f, "json", null);
        String text = new GsonBuilder().setPrettyPrinting().create().toJson(o);
        if (out != null) Files.writeString(Path.of(out), text + "\n", StandardCharsets.UTF_8);
        System.out.println(text);
    }

    private static TargetIndex unusedPlaceholder() { return null; }

    private static TinyMappings readMappings(Path mappingsJar) throws IOException {
        if (mappingsJar.toString().endsWith(".tiny")) {
            try (InputStream in = Files.newInputStream(mappingsJar)) {
                return TinyMappings.read(in);
            }
        }
        try (ZipFile zf = new ZipFile(mappingsJar.toFile())) {
            var e = zf.getEntry("mappings/mappings.tiny");
            if (e == null) throw new IOException("no mappings/mappings.tiny in " + mappingsJar);
            try (InputStream in = zf.getInputStream(e)) {
                return TinyMappings.read(in);
            }
        }
    }

    /** Real, body-preserving remap (official -> intermediary), used for target-game stubs. */
    private static void remapJar(String[] args) throws IOException {
        Map<String, List<String>> f = flags(args, 1);
        Path in = Path.of(require(f, "in"));
        Path out = Path.of(require(f, "out"));
        Path mappings = Path.of(require(f, "mappings"));
        long t0 = System.nanoTime();
        new top.mcbridge1201.remap.JarRemapper(readMappings(mappings)).remap(in, out);
        System.out.printf("wrote %s in %d ms (sha256 %s)%n",
                out, (System.nanoTime() - t0) / 1_000_000, ArtifactScanner.sha256(out));
    }

    private static void indexInfo(String[] args) throws IOException {
        Map<String, List<String>> f = flags(args, 1);
        Path clientJar = Path.of(require(f, "client-jar"));
        TinyMappings tm = readMappings(Path.of(require(f, "mappings")));
        TargetIndex idx = IndexBuilder.minecraft(clientJar, tm);
        for (String api : f.getOrDefault("api", List.of())) IndexBuilder.apiJar(Path.of(api), idx);
        System.out.printf("classes=%d methods=%d mappings=%d%n", idx.classCount(), idx.methodCount(), tm.classMap.size());
    }

    /** Instrument a tool copy: make one boolean method return false (local workaround only). */
    /** Debug helper: print the references collected from one class inside a jar. */
    private static void dumpRefs(String[] args) throws IOException {
        Map<String, List<String>> f = flags(args, 1);
        Path jar = Path.of(require(f, "jar"));
        String cls = require(f, "class").replace('.', '/');
        try (ZipFile zf = new ZipFile(jar.toFile())) {
            var e = zf.getEntry(cls + ".class");
            if (e == null) {
                System.err.println("class not found: " + cls);
                System.exit(2);
            }
            byte[] bytes = zf.getInputStream(e).readAllBytes();
            for (var r : top.mcbridge1201.scan.RefCollector.collect(bytes, cls)) {
                System.out.printf("%-6s %s %s %s%n", r.kind(), r.owner(),
                        r.name() == null ? "" : r.name(), r.desc() == null ? "" : r.desc());
            }
        }
    }

    private static Path resolveProfileArtifact(Path root, TargetProfile.Artifact artifact) {
        if (artifact == null || artifact.path == null || artifact.path.isBlank()) return null;
        Path path = Path.of(artifact.path);
        return path.isAbsolute() ? path : root.resolve(path);
    }

    private static List<Path> readProfileLibClosure(Path root, TargetProfile.Artifact artifact)
            throws IOException {
        Path closure = resolveProfileArtifact(root, artifact);
        if (closure == null) return List.of();
        try {
            JsonObject json = new GsonBuilder().create().fromJson(
                    Files.readString(closure, StandardCharsets.UTF_8), JsonObject.class);
            if (json == null || !json.has("classpath") || !json.get("classpath").isJsonArray()) {
                throw new IOException("library closure has no classpath array: " + closure);
            }
            List<Path> paths = new ArrayList<>();
            for (var item : json.getAsJsonArray("classpath")) {
                if (!item.isJsonPrimitive() || !item.getAsJsonPrimitive().isString()) {
                    throw new IOException("library closure contains a non-string path: " + closure);
                }
                Path path = Path.of(item.getAsString());
                paths.add(path.isAbsolute() ? path : root.resolve(path));
            }
            return paths;
        } catch (com.google.gson.JsonParseException | IllegalStateException e) {
            throw new IOException("invalid library closure: " + closure, e);
        }
    }

    /** Map the CLI flags onto the profile validator's input. */
    private static TargetProfile.Input targetInput(Map<String, List<String>> f, TargetProfile profile) {
        TargetProfile.Input in = new TargetProfile.Input();
        String root = one(f, "root", null);
        in.root = root != null ? Path.of(root).toAbsolutePath() : Path.of("").toAbsolutePath();
        for (String r : f.getOrDefault("rules", List.of())) in.ruleFiles.add(Path.of(r));
        if (profile != null && f.containsKey("rules-from-profile")) {
            for (String rel : profile.pipeline.ruleOrder) {
                Path rp = Path.of(rel);
                in.ruleFiles.add(rp.isAbsolute() ? rp : in.root.resolve(rp));
            }
        }
        for (String b : f.getOrDefault("bridge-dir", List.of())) in.bridgeDirs.add(Path.of(b));
        String cj = one(f, "client-jar", null);
        in.clientJar = cj != null ? Path.of(cj)
                : profile == null ? null : resolveProfileArtifact(in.root, profile.indices.clientJar);
        String mp = one(f, "mappings", null);
        in.mappings = mp != null ? Path.of(mp)
                : profile == null ? null : resolveProfileArtifact(in.root, profile.indices.mappings);
        for (String a : f.getOrDefault("api", List.of())) in.apiJars.add(Path.of(a));
        if (in.apiJars.isEmpty() && profile != null && profile.indices.api != null) {
            for (TargetProfile.Artifact a : profile.indices.api) {
                Path path = resolveProfileArtifact(in.root, a);
                if (path != null) in.apiJars.add(path);
            }
        }
        for (String l : f.getOrDefault("lib", List.of())) in.libs.add(Path.of(l));
        if (in.libs.isEmpty() && profile != null && profile.indices.libs != null) {
            for (TargetProfile.Artifact a : profile.indices.libs) {
                Path path = resolveProfileArtifact(in.root, a);
                if (path != null) in.libs.add(path);
            }
        }
        in.allowMissingIndices = f.containsKey("allow-missing-indices");
        in.verifyIndexHashes = !f.containsKey("no-hash");
        return in;
    }

    /**
     * Dry-run target gate: load one profile, validate it against the rule package, index files and
     * bridge classes on disk, and write a machine-readable verdict. This never touches a jar, so it
     * is the cheap way to prove "a wrong target/namespace/dependency stops before conversion".
     */
    private static void profileCheck(String[] args) throws IOException {
        Map<String, List<String>> f = flags(args, 1);
        Path profilePath = Path.of(require(f, "profile"));
        TargetProfile profile;
        try {
            profile = TargetProfile.load(profilePath);
        } catch (IOException e) {
            System.err.println("invalid profile " + profilePath + ": " + e.getMessage());
            System.exit(2);
            return;
        }
        TargetProfile.Input in = targetInput(f, profile);
        List<TargetProfile.Problem> problems = profile.validate(in);
        int errors = 0;
        int warnings = 0;
        for (TargetProfile.Problem p : problems) {
            System.out.println("  " + p);
            if (p.isError()) {
                errors++;
            } else {
                warnings++;
            }
        }
        boolean strict = f.containsKey("strict");
        boolean passed = errors == 0 && (!strict || warnings == 0);
        System.out.printf("profile %s -> target %s (%s %s, java %d, class major %d, ns %s, abi %s)%n",
                profile.profileId, profile.target.id, profile.target.loader, profile.target.minecraft,
                profile.target.javaMajor, profile.target.classMajorMax, profile.target.namespace,
                profile.pipeline.bridgeAbi);
        System.out.printf("checked %d rule file(s), %d bridge dir(s); errors=%d warnings=%d -> %s%n",
                in.ruleFiles.size(), in.bridgeDirs.size(), errors, warnings,
                passed ? "PASS" : "FAIL");
        String out = one(f, "json", null);
        if (out != null) {
            JsonObject o = new JsonObject();
            o.add("profile", profile.toJson());
            o.addProperty("ruleFiles", in.ruleFiles.size());
            o.addProperty("bridgeDirs", in.bridgeDirs.size());
            o.addProperty("errors", errors);
            o.addProperty("warnings", warnings);
            o.addProperty("strict", strict);
            o.addProperty("passed", passed);
            JsonArray arr = new JsonArray();
            for (TargetProfile.Problem p : problems) {
                JsonObject po = new JsonObject();
                po.addProperty("severity", p.severity);
                po.addProperty("code", p.code);
                po.addProperty("message", p.message);
                arr.add(po);
            }
            o.add("problems", arr);
            Files.writeString(Path.of(out), new GsonBuilder().setPrettyPrinting().create().toJson(o) + "\n",
                    StandardCharsets.UTF_8);
            System.out.println("wrote " + out);
        }
        if (!passed) {
            System.exit(3);
        }
    }

    /** Apply versioned transform rules (field redirects) and embed the bridge classes. */
    private static void patchJar(String[] args) throws IOException {
        Map<String, List<String>> f = flags(args, 1);
        if (f.containsKey("allow-missing-indices") || f.containsKey("no-hash")) {
            System.err.println("patch requires complete, hash-verified indices; use profile-check for relaxed checks");
            System.exit(2);
            return;
        }
        Path in = Path.of(require(f, "in"));
        Path out = Path.of(require(f, "out"));
        String rootArg = one(f, "root", null);
        Path root = rootArg != null ? Path.of(rootArg).toAbsolutePath() : Path.of("").toAbsolutePath();
        String profileArg = one(f, "profile", null);
        TargetProfile profile = null;
        if (profileArg != null) {
            try {
                profile = TargetProfile.load(Path.of(profileArg));
            } catch (IOException e) {
                System.err.println("invalid profile " + profileArg + ": " + e.getMessage());
                System.exit(2);
                return;
            }
        }
        List<String> rulePaths = new ArrayList<>(f.getOrDefault("rules", List.of()));
        if (profile != null && f.containsKey("rules-from-profile")) {
            // The profile's ruleOrder is the authoritative sequence; taking it from there is the
            // only way two callers cannot end up applying the same package in a different order.
            for (String rel : profile.pipeline.ruleOrder) {
                Path rp = Path.of(rel);
                rulePaths.add((rp.isAbsolute() ? rp : root.resolve(rp)).toString());
            }
        }
        if (rulePaths.isEmpty()) {
            System.err.println("missing --rules");
            System.exit(2);
        }
        var rules = new top.mcbridge1201.rules.RuleSet();
        String target = null;
        for (String rp : rulePaths) {
            top.mcbridge1201.rules.RuleSet part;
            try {
                part = top.mcbridge1201.rules.RuleSet.load(Path.of(rp));
            } catch (IOException e) {
                System.err.println("invalid rule file " + rp + ": " + e.getMessage());
                System.exit(2);
                return;
            }
            if (target == null) {
                target = part.target;
            } else if (!target.equals(part.target)) {
                System.err.println("rule target mismatch: " + rp + " is " + part.target + ", expected " + target);
                System.exit(2);
            }
            if (rules.version == null) rules.version = part.version;
            if (rules.target == null) rules.target = part.target;
            rules.fieldRedirects.addAll(part.fieldRedirects);
            rules.methodRedirects.addAll(part.methodRedirects);
            rules.methodRenames.addAll(part.methodRenames);
            rules.bodyRedirects.addAll(part.bodyRedirects);
            rules.superclassReplacements.addAll(part.superclassReplacements);
            rules.callSiteAdaptations.addAll(part.callSiteAdaptations);
            rules.constructorRedirects.addAll(part.constructorRedirects);
            rules.signatureAdaptations.addAll(part.signatureAdaptations);
            rules.mixinCallbackAdaptations.addAll(part.mixinCallbackAdaptations);
            rules.mixinClassReplacements.addAll(part.mixinClassReplacements);
            rules.mixinConfigAdditions.addAll(part.mixinConfigAdditions);
            rules.mixinStrips.addAll(part.mixinStrips);
            rules.registrationKeys.addAll(part.registrationKeys);
            rules.insertBeforeCalls.addAll(part.insertBeforeCalls);
        }
        TargetIndex idx = null;
        TargetProfile.Input resolvedInput = targetInput(f, profile);
        if (resolvedInput.clientJar != null && resolvedInput.mappings != null) {
            idx = IndexBuilder.minecraft(resolvedInput.clientJar, readMappings(resolvedInput.mappings));
            for (Path api : resolvedInput.apiJars) IndexBuilder.apiJar(api, idx);
            List<Path> libraries = new ArrayList<>(resolvedInput.libs);
            if (libraries.isEmpty() && profile != null) {
                libraries.addAll(readProfileLibClosure(root, profile.indices.libClosure));
            }
            for (Path lib : libraries) IndexBuilder.apiJar(lib, idx);
        }
        String requestedTarget = one(f, "target", null);
        if (requestedTarget != null && !requestedTarget.equals(target)) {
            System.err.println("requested --target " + requestedTarget + " but rules target " + target);
            System.exit(2);
        }
        if (profile != null) {
            if (!profile.target.id.equals(target)) {
                System.err.println("rules target " + target + " != profile target " + profile.target.id
                        + "; refusing to convert this jar against another target's rule package");
                System.exit(2);
                return;
            }
            List<TargetProfile.Problem> errors = new ArrayList<>();
            for (TargetProfile.Problem p : profile.validate(targetInput(f, profile))) {
                System.out.println("  profile " + p);
                if (p.isError()) {
                    errors.add(p);
                }
            }
            if (!errors.isEmpty()) {
                System.err.println("profile " + profile.profileId + " rejected: " + errors.size()
                        + " error(s); no jar was written");
                System.exit(2);
                return;
            }
            System.out.printf("profile %s accepted (java %d, class major %d, abi %s)%n",
                    profile.profileId, profile.target.javaMajor, profile.target.classMajorMax,
                    profile.pipeline.bridgeAbi);
        }
        System.out.printf("validated %d rule file(s): schema=%s target=%s%n",
                rulePaths.size(), rules.version, target);
        List<String> bridgeDirs = new ArrayList<>(f.getOrDefault("bridge-dir", List.of()));
        // A target profile owns its compiled bridge locations. Load both the normal javac bridges
        // and optional server-side Mixin ports so callers cannot accidentally omit Lithium's
        // replacement class by passing only the client bridge directory. Explicit directories are
        // still accepted for legacy profiles and isolated tests.
        if (profile != null && profile.pipeline != null && profile.pipeline.output != null) {
            addProfileBridgeDir(bridgeDirs, root, profile.pipeline.output.bridgeClasses);
            addProfileBridgeDir(bridgeDirs, root, profile.pipeline.output.mixinClasses);
        }
        Map<String, byte[]> bridgeClasses = loadBridgeClasses(bridgeDirs);
        Path output = out.toAbsolutePath();
        Files.createDirectories(output.getParent());
        Path temporary = Files.createTempFile(output.getParent(), "." + output.getFileName() + ".", ".tmp");
        boolean committed = false;
        try {
            var res = top.mcbridge1201.rules.JarPatcher.patch(in, temporary, rules, idx, bridgeClasses);
            res.applied().forEach((k, v) -> System.out.printf("  rule %s applied %d time(s)%n", k, v));
            List<String> required = f.getOrDefault("require-hit", List.of());
            if (!required.isEmpty()) {
                List<String> missing = new ArrayList<>();
                for (String id : required) {
                    if (res.applied().getOrDefault(id, 0) == 0) missing.add(id);
                }
                if (!missing.isEmpty()) {
                    Files.deleteIfExists(temporary);
                    if (alreadyPatched(in)) {
                        System.err.println("required rule(s) not matched: " + missing);
                        System.err.println("input already contains mcbridge1201 bridge classes; it looks patched. "
                                + "Pass a freshly converted jar instead of a patched one.");
                        System.exit(4);
                        return;
                    }
                    System.err.println("required rule(s) did not match: " + missing);
                    System.err.println("refusing to report success; check the input jar and rule set.");
                    System.exit(3);
                    return;
                }
                System.out.printf("required hits satisfied: %s%n", required);
            }
            try {
                Files.move(temporary, output, StandardCopyOption.REPLACE_EXISTING,
                        StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException e) {
                Files.move(temporary, output, StandardCopyOption.REPLACE_EXISTING);
            }
            committed = true;
            System.out.printf("patched %s -> %s (classes changed=%d)%n", in.getFileName(), out.getFileName(), res.classes());
            System.out.printf("  bridges embedded: %s%n", res.bridges());
            System.out.printf("  javac bridges: %s%n", res.externalBridges());
            System.out.printf("  sha256 %s%n", ArtifactScanner.sha256(output));
        } finally {
            if (!committed) Files.deleteIfExists(temporary);
        }
    }

    /** True when the jar already carries our bridge classes at top level or in a nested jar. */
    private static boolean alreadyPatched(Path jar) throws IOException {
        try (ZipFile zf = new ZipFile(jar.toFile())) {
            boolean topLevel = zf.stream().map(java.util.zip.ZipEntry::getName)
                    .anyMatch(n -> n.startsWith("top/mcbridge1201/bridge/") && n.endsWith(".class"));
            if (topLevel) {
                return true;
            }
            for (var e : java.util.Collections.list(zf.entries())) {
                if (e.getName().startsWith("META-INF/jars/") && e.getName().endsWith(".jar")) {
                    try (var in = zf.getInputStream(e);
                         var nested = new java.util.zip.ZipInputStream(in)) {
                        for (var ne = nested.getNextEntry(); ne != null; ne = nested.getNextEntry()) {
                            if (ne.getName().startsWith("top/mcbridge1201/bridge/")
                                    && ne.getName().endsWith(".class")) {
                                return true;
                            }
                        }
                    }
                }
            }
            return false;
        }
    }

    /** Load javac output ({@code <dir>/top/.../Foo.class}) keyed by internal class name. */
    private static void addProfileBridgeDir(List<String> dirs, Path root, String configured) {
        if (configured == null || configured.isBlank()) return;
        Path path = Path.of(configured);
        if (!path.isAbsolute()) path = root.resolve(path);
        String normalized = path.toAbsolutePath().normalize().toString();
        for (String existing : dirs) {
            if (Path.of(existing).toAbsolutePath().normalize().toString().equals(normalized)) return;
        }
        dirs.add(normalized);
    }

    private static Map<String, byte[]> loadBridgeClasses(List<String> dirs) throws IOException {
        Map<String, byte[]> out = new LinkedHashMap<>();
        for (String dir : dirs) {
            Path root = Path.of(dir);
            if (!Files.isDirectory(root)) {
                throw new IOException("--bridge-dir is not a directory: " + root);
            }
            try (Stream<Path> s = Files.walk(root)) {
                for (Path p : s.filter(Files::isRegularFile)
                        .filter(p -> p.toString().endsWith(".class")).sorted().toList()) {
                    String rel = root.relativize(p).toString().replace('\\', '/');
                    String internal = rel.substring(0, rel.length() - ".class".length());
                    out.put(internal, Files.readAllBytes(p));
                }
            }
        }
        return out;
    }

    private static void patchReadOnly(String[] args) throws IOException {
        Map<String, List<String>> f = flags(args, 1);
        Path in = Path.of(require(f, "in"));
        Path out = Path.of(require(f, "out"));
        String cls = one(f, "class", "net/fabricmc/tinyremapper/FileSystemReference");
        String method = one(f, "method", "isReadOnly");
        top.mcbridge1201.remap.ReadOnlyGuardPatcher.patch(in, out, cls, method);
        System.out.printf("patched %s#%s in %s -> %s%n", cls, method, in.getFileName(), out.getFileName());
    }

    private static String require(Map<String, List<String>> f, String k) {
        String v = one(f, k, null);
        if (v == null) {
            System.err.println("missing --" + k);
            System.exit(2);
        }
        return v;
    }

    private static void analyze(String[] args) throws Exception {
        Map<String, List<String>> f = flags(args, 1);
        Path mods = Path.of(require(f, "mods"));
        Path clientJar = Path.of(require(f, "client-jar"));
        Path mappings = Path.of(require(f, "mappings"));
        List<Path> apiJars = f.getOrDefault("api", List.of()).stream().map(Path::of).toList();
        String target = one(f, "target", "1.21.1");
        String targetLoader = one(f, "target-loader", "fabric");
        Path out = Path.of(require(f, "out"));

        long t0 = System.nanoTime();
        TinyMappings tm = readMappings(mappings);
        TargetIndex mcIndex = IndexBuilder.minecraft(clientJar, tm);
        TargetIndex full = mcIndex;
        for (Path api : apiJars) IndexBuilder.apiJar(api, full);
        TargetIndex sourceIndex = null;
        TargetIndex sourceApiIndex = null;
        String srcJar = one(f, "source-client-jar", null);
        String srcMap = one(f, "source-mappings", null);
        if (srcJar != null && srcMap != null) {
            sourceIndex = IndexBuilder.minecraft(Path.of(srcJar), readMappings(Path.of(srcMap)));
            sourceApiIndex = new TargetIndex("fabric-api-source");
            for (String api : f.getOrDefault("source-api", List.of())) {
                IndexBuilder.apiJar(Path.of(api), sourceApiIndex);
            }
        }
        long indexMs = (System.nanoTime() - t0) / 1_000_000;

        Analyzer analyzer = new Analyzer(mcIndex, full, targetLoader, sourceIndex, sourceApiIndex);
        JsonObject plan = new JsonObject();
        plan.addProperty("schemaVersion", "0.1-draft");
        plan.addProperty("generatedAt", now());
        plan.addProperty("tool", "mcbridge1201 " + VERSION);
        plan.addProperty("note", "Static analysis only. No game was launched; static stage ANALYZED does not imply VERIFIED/BOOTED/CONTRACT_PASSED.");
        JsonObject targetObj = new JsonObject();
        targetObj.addProperty("minecraft", target);
        targetObj.addProperty("loader", targetLoader);
        targetObj.addProperty("clientJar", clientJar.toAbsolutePath().toString());
        targetObj.addProperty("clientJarSha256", ArtifactScanner.sha256(clientJar));
        targetObj.addProperty("mappings", mappings.toAbsolutePath().toString());
        targetObj.addProperty("mappingsSha256", ArtifactScanner.sha256(mappings));
        targetObj.addProperty("indexClasses", mcIndex.classCount());
        targetObj.addProperty("indexMembers", mcIndex.methodCount());
        targetObj.addProperty("indexBuildMs", indexMs);
        JsonArray apis = new JsonArray();
        for (Path p : apiJars) {
            JsonObject a = new JsonObject();
            a.addProperty("path", p.toAbsolutePath().toString());
            a.addProperty("sha256", ArtifactScanner.sha256(p));
            apis.add(a);
        }
        targetObj.add("apiJars", apis);
        plan.add("target", targetObj);

        List<Path> jars;
        try (Stream<Path> s = Files.walk(mods, 2)) {
            jars = s.filter(p -> p.toString().endsWith(".jar") && Files.isRegularFile(p)).sorted().toList();
        }
        JsonArray artifacts = new JsonArray();
        int blocked = 0, clean = 0, needsDep = 0, wrongLoader = 0, needsIndex = 0, unknown = 0;
        for (Path jar : jars) {
            ArtifactScanner.Artifact a = ArtifactScanner.scan(jar);
            Analyzer.Result r = analyzer.analyze(a);
            // Analyzer already resolves overlapping causes. Never treat a new verdict as clean.
            switch (r.verdict == null ? "" : r.verdict) {
                case "blocked_static" -> blocked++;
                case "needs_dependency" -> needsDep++;
                case "wrong_loader" -> wrongLoader++;
                case "needs_namespace_index" -> needsIndex++;
                case "clean_static" -> clean++;
                default -> unknown++;
            }
            artifacts.add(toJson(a, r));
            System.out.printf("%-42s %-14s missingClass=%-4d missingMember=%-4d mismatch=%-3d apiMissing=%-3d external=%-3d%n",
                    a.file, r.verdict, r.counts.get("missingClass"), r.counts.get("missingMember"),
                    r.counts.get("descMismatch"), r.counts.get("missingApiClass"), r.external.size());
        }
        plan.add("artifacts", artifacts);
        JsonObject summary = new JsonObject();
        summary.addProperty("artifacts", artifacts.size());
        summary.addProperty("blockedStatic", blocked);
        summary.addProperty("needsDependency", needsDep);
        summary.addProperty("wrongLoader", wrongLoader);
        summary.addProperty("needsNamespaceIndex", needsIndex);
        summary.addProperty("unknown", unknown);
        summary.addProperty("cleanStatic", clean);
        plan.add("summary", summary);

        Files.createDirectories(out.toAbsolutePath().getParent());
        Files.writeString(out, new GsonBuilder().setPrettyPrinting().create().toJson(plan) + "\n", StandardCharsets.UTF_8);
        String md = one(f, "markdown", null);
        if (md != null) {
            Files.writeString(Path.of(md), markdown(plan), StandardCharsets.UTF_8);
        }
        System.out.println("wrote " + out);
    }

    private static JsonObject toJson(ArtifactScanner.Artifact a, Analyzer.Result r) {
        JsonObject o = new JsonObject();
        o.addProperty("file", a.file);
        o.addProperty("sha256", a.sha256);
        o.addProperty("size", a.size);
        o.addProperty("loader", a.loader);
        JsonArray meta = new JsonArray();
        a.metadataFiles.forEach(meta::add);
        o.add("metadataFiles", meta);
        o.addProperty("modId", a.modId);
        o.addProperty("version", a.version);
        o.addProperty("displayName", a.displayName);
        o.addProperty("environment", a.environment);
        JsonObject deps = new JsonObject();
        a.depends.forEach(deps::addProperty);
        o.add("depends", deps);
        o.addProperty("classes", a.classCount);
        o.addProperty("classFileMajorMax", a.classFileVersionMax);
        o.addProperty("nestedJars", a.nestedJars.size());
        o.addProperty("signed", !a.signatureFiles.isEmpty());
        o.addProperty("accessWideners", a.accessWidenerCount);
        o.addProperty("verdict", r.verdict);
        o.addProperty("stage", "ANALYZED");
        JsonObject counts = new JsonObject();
        r.counts.forEach(counts::addProperty);
        counts.addProperty("externalPackages", r.external.size());
        o.add("counts", counts);
        o.add("missingClass", items(r.missingClass));
        o.add("missingMember", items(r.missingMember));
        o.add("descMismatch", items(r.descMismatch));
        o.add("missingApiClass", items(r.missingApiClass));
        o.add("missingApiMember", items(r.missingApiMember));
        o.add("wrongLoaderNamespace", items(r.wrongLoader));
        o.add("unmappedNamespace", items(r.unmappedNamespace));
        o.add("externalPackages", items(r.external));
        JsonObject mixins = new JsonObject();
        mixins.addProperty("configs", a.mixinConfigs.size());
        mixins.addProperty("classes", r.mixinClassCount);
        mixins.addProperty("injections", r.mixinInjectionCount);
        mixins.addProperty("atTargets", r.mixinAtTargetCount);
        mixins.addProperty("atOrdinals", r.mixinAtOrdinalCount);
        JsonArray mt = new JsonArray();
        r.unresolvedMixinTargets.forEach(mt::add);
        mixins.add("unresolvedTargets", mt);
        JsonArray mi = new JsonArray();
        r.unresolvedMixinInjections.forEach(mi::add);
        mixins.add("unresolvedInjections", mi);
        o.add("mixins", mixins);
        JsonArray notes = new JsonArray();
        r.notes.forEach(notes::add);
        o.add("notes", notes);
        return o;
    }

    private static JsonArray items(List<Analyzer.Item> items) {
        JsonArray arr = new JsonArray();
        for (Analyzer.Item i : items) {
            JsonObject o = new JsonObject();
            o.addProperty("owner", i.owner);
            if (i.name != null) o.addProperty("name", i.name);
            if (i.desc != null) o.addProperty("desc", i.desc);
            o.addProperty("kind", i.kind);
            o.addProperty("refs", i.refCount);
            if (i.sources != null) {
                JsonArray s = new JsonArray();
                i.sources.forEach(s::add);
                o.add("sources", s);
            }
            if (i.note != null) o.addProperty("note", i.note);
            if (i.presentInSource != null) o.addProperty("presentInSource", i.presentInSource);
            arr.add(o);
        }
        return arr;
    }

    private static String markdown(JsonObject plan) {
        StringBuilder sb = new StringBuilder();
        JsonObject t = plan.getAsJsonObject("target");
        sb.append("# Static damage matrix (generated)\n\n");
        sb.append("Target: ").append(t.get("minecraft").getAsString()).append(" / ")
                .append(t.get("loader").getAsString()).append("\n\n");
        sb.append("| artifact | loader | verdict | missing class | missing member | desc mismatch | api class | api member | unmapped ns refs | mixin targets unresolved | mixin injections unresolved |\n");
        sb.append("|---|---|---|---|---|---|---|---|---|---|---|\n");
        for (var el : plan.getAsJsonArray("artifacts")) {
            JsonObject a = el.getAsJsonObject();
            JsonObject c = a.getAsJsonObject("counts");
            sb.append("| ").append(a.get("file").getAsString()).append(" | ")
                    .append(a.get("loader").getAsString()).append(" | ")
                    .append(a.get("verdict").getAsString()).append(" | ")
                    .append(c.get("missingClass")).append(" | ")
                    .append(c.get("missingMember")).append(" | ")
                    .append(c.get("descMismatch")).append(" | ")
                    .append(c.get("missingApiClass")).append(" | ")
                    .append(c.get("missingApiMember")).append(" | ")
                    .append(c.get("unmappedNamespaceRefs")).append(" | ")
                    .append(c.get("mixinTargetsUnresolved")).append(" | ")
                    .append(c.get("mixinInjectionsUnresolved")).append(" |\n");
        }
        sb.append("\nGenerated ").append(plan.get("generatedAt").getAsString())
                .append(" by ").append(plan.get("tool").getAsString()).append(".\n");
        return sb.toString();
    }

    private static String now() {
        return OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME);
    }
}
