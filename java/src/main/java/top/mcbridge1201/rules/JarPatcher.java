package top.mcbridge1201.rules;

import org.objectweb.asm.ClassReader;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.Type;
import org.objectweb.asm.tree.AbstractInsnNode;
import org.objectweb.asm.tree.AnnotationNode;
import org.objectweb.asm.tree.ClassNode;
import org.objectweb.asm.tree.FieldInsnNode;
import org.objectweb.asm.tree.InsnList;
import org.objectweb.asm.tree.InsnNode;
import org.objectweb.asm.tree.LabelNode;
import org.objectweb.asm.tree.LocalVariableNode;
import org.objectweb.asm.tree.MethodInsnNode;
import org.objectweb.asm.tree.MethodNode;
import org.objectweb.asm.tree.ParameterNode;
import org.objectweb.asm.tree.VarInsnNode;

import java.io.BufferedOutputStream;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipOutputStream;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

/**
 * Applies {@link RuleSet} rewrites to a jar (recursing into nested jars) and embeds the
 * referenced bridge classes. Deterministic output (fixed entry timestamps), no zipfs.
 */
public final class JarPatcher {
    public record Result(Map<String, Integer> applied, int classes, Set<String> bridges,
                         int nestedJars, Set<String> externalBridges) {}

    private static final class Stats {
        final Map<String, Integer> applied = new TreeMap<>();
        final Set<String> bridges = new TreeSet<>();
        final Set<String> external = new TreeSet<>();
        int classes;
        int nested;
    }

    public static Result patch(Path in, Path out, RuleSet rules) throws IOException {
        return patch(in, out, rules, null, Map.of());
    }

    /**
     * @param targetIndex optional 1.21.1 index; when present, method-reference constant kinds
     *                    are corrected (a class that became an interface needs an
     *                    InterfaceMethodref, otherwise the JVM throws IncompatibleClassChangeError:
     *                    observed for {@code com.mojang.serialization.DataResult} after 1.20.5).
     */
    public static Result patch(Path in, Path out, RuleSet rules,
                               top.mcbridge1201.index.TargetIndex targetIndex) throws IOException {
        return patch(in, out, rules, targetIndex, Map.of());
    }

    /**
     * @param bridgeClasses javac-compiled bridge classes keyed by internal name (e.g.
     *                      {@code top/mcbridge1201/bridge/Foo}). Used by call-site adaptations,
     *                      whose bridges are Java source compiled against the target stub rather
     *                      than generated as ASM. Nested classes named {@code Foo$Bar} are
     *                      embedded with their outer class.
     */
    public static Result patch(Path in, Path out, RuleSet rules,
                               top.mcbridge1201.index.TargetIndex targetIndex,
                               Map<String, byte[]> bridgeClasses) throws IOException {
        Map<String, byte[]> entries = new LinkedHashMap<>();
        try (ZipFile zf = new ZipFile(in.toFile())) {
            var en = zf.entries();
            while (en.hasMoreElements()) {
                var e = en.nextElement();
                if (e.isDirectory()) continue;
                entries.put(e.getName(), readAll(zf.getInputStream(e)));
            }
        }
        Stats st = new Stats();
        Map<String, byte[]> patched = patchEntries(entries, rules, targetIndex, st, true, bridgeClasses);
        // Full mixin implementation ports (API shape changed, not just a descriptor).
        for (RuleSet.MixinClassReplacement r : rules.mixinClassReplacements) {
            // The target profile is shared by many artifacts. A replacement is applicable only
            // when this artifact actually contains the mixin class. Requiring every optional
            // replacement for every input made unrelated mods fail before any useful rewrite ran.
            // A missing class in a mod that carries the replacement is still a hard error below.
            if (!entries.containsKey(r.targetClass + ".class")) {
                continue;
            }
            if (bridgeClasses == null || !bridgeClasses.containsKey(r.replacementClass)) {
                throw new IllegalArgumentException("compiled mixin replacement missing: "
                        + r.replacementClass + " (use --bridge-dir)");
            }
            patched.put(r.targetClass + ".class", bridgeClasses.get(r.replacementClass));
            st.external.add(r.replacementClass);
            for (String helper : r.alsoEmbed) {
                if (bridgeClasses == null || !bridgeClasses.containsKey(helper)) {
                    throw new IllegalArgumentException("compiled helper class missing: " + helper);
                }
                patched.put(helper + ".class", bridgeClasses.get(helper));
                st.external.add(helper);
            }
            st.applied.merge(r.id, 1, Integer::sum);
        }
        // Re-enable classes that an earlier conversion stripped from a mixin config.
        for (RuleSet.MixinConfigAddition a : rules.mixinConfigAdditions) {
            byte[] cfg = patched.get(a.config);
            if (cfg == null) {
                // Like class replacements, config additions belong to the artifact that owns the
                // config. The shared target rule package can contain additions for optional mods.
                // Skip absent configs and keep the hard failure for malformed configs below.
                continue;
            }
            JsonObject root = JsonParser.parseString(new String(cfg, StandardCharsets.UTF_8)).getAsJsonObject();
            String key = root.has("client") ? "client" : "mixins";
            JsonArray list = root.has(key) ? root.getAsJsonArray(key) : new JsonArray();
            boolean present = false;
            for (JsonElement el : list) {
                if (el.isJsonPrimitive() && el.getAsString().equals(a.mixinClass)) {
                    present = true;
                    break;
                }
            }
            if (!present) {
                list.add(a.mixinClass);
            }
            root.add(key, list);
            patched.put(a.config, root.toString().getBytes(StandardCharsets.UTF_8));
            st.applied.merge(a.id, 1, Integer::sum);
        }
        Files.createDirectories(out.toAbsolutePath().getParent());
        writeZip(patched, out);
        return new Result(st.applied, st.classes, st.bridges, st.nested, st.external);
    }

    private static Map<String, byte[]> patchEntries(Map<String, byte[]> entries, RuleSet rules,
                                                    top.mcbridge1201.index.TargetIndex idx,
                                                    Stats st, boolean topLevel,
                                                    Map<String, byte[]> bridgeClasses) {
        Map<String, byte[]> out = new LinkedHashMap<>();
        Set<String> used = new TreeSet<>();
        // Which class extends which, for this jar level. Rules like render-widget-override used to
        // apply to every class that declared the method, including classes that do not extend
        // ClickableWidget at all - Cloth Config's list widget extends class_362 and must keep
        // method_25394, because that is still the Renderable entry point in 1.21.1. Renaming it
        // there silently produced a list with thirteen rows that never painted.
        Map<String, String> superOf = superNames(entries);
        for (Map.Entry<String, byte[]> e : entries.entrySet()) {
            String name = e.getKey();
            if (name.startsWith("META-INF/") && (name.endsWith(".SF") || name.endsWith(".RSA")
                    || name.endsWith(".DSA") || name.endsWith(".EC"))) {
                continue; // patched content invalidates signatures
            }
            if (name.endsWith(".jar") && looksLikeZip(e.getValue())) {
                Map<String, byte[]> nested = readZip(e.getValue());
                Map<String, byte[]> fixed = patchEntries(nested, rules, idx, st, false, bridgeClasses);
                out.put(name, writeZipBytes(fixed));
                st.nested++;
                continue;
            }
            RuleSet.MixinStrip strip = rules.mixinStripFor(name);
            if (strip != null) {
                out.put(name, stripMixinConfig(e.getValue(), strip, st));
                continue;
            }
            List<RuleSet.MixinCallbackAdaptation> refmaps = rules.refmapAdaptationsFor(name);
            if (!refmaps.isEmpty()) {
                out.put(name, patchRefmap(e.getValue(), refmaps, st));
                continue;
            }
            if (!name.endsWith(".class")) {
                out.put(name, e.getValue());
                continue;
            }
            byte[] bytes = patchClass(e.getValue(), rules, idx, st, used, superOf);
            out.put(name, bytes);
        }
        embedUsedBridges(out, used, st, bridgeClasses);
        return out;
    }

    /** Class name -> superclass name for every class in this jar level. */
    private static Map<String, String> superNames(Map<String, byte[]> entries) {
        Map<String, String> out = new HashMap<>();
        for (Map.Entry<String, byte[]> e : entries.entrySet()) {
            if (!e.getKey().endsWith(".class")) {
                continue;
            }
            try {
                ClassReader cr = new ClassReader(e.getValue());
                out.put(cr.getClassName(), cr.getSuperName());
            } catch (RuntimeException ignored) {
                // a class the reader cannot parse cannot be judged either way; it simply will not
                // be listed as an ancestor
            }
        }
        return out;
    }

    /**
     * True when {@code name} is {@code target} or inherits from it. The jar's own classes come from
     * {@code superOf}; classes outside the jar (Minecraft itself) are looked up in the optional
     * target index, which is why {@code patch} needs {@code --client-jar} for rules that use
     * {@code onlyIfExtends}. An unresolvable link ends the walk: not knowing an ancestor is not
     * evidence of having it.
     */
    private static boolean extendsType(String name, Map<String, String> superOf,
                                       top.mcbridge1201.index.TargetIndex idx, String target) {
        String cur = name;
        for (int guard = 0; guard < 64 && cur != null; guard++) {
            if (cur.equals(target)) {
                return true;
            }
            String next = superOf.get(cur);
            if (next == null && idx != null) {
                var info = idx.classes.get(cur);
                if (info != null) {
                    next = info.superName;
                }
            }
            cur = next;
        }
        return false;
    }

    /**
     * Embeds only the bridges referenced by this jar into this jar. A bridge referenced from a
     * nested jar must live in that nested jar: Fabric gives nested jars their own class loader,
     * so a top-level copy is not visible there.
     */
    private static boolean isBridgeArtifact(String name) {
        return name.startsWith("top/mcbridge1201/bridge/");
    }

    private static void embedUsedBridges(Map<String, byte[]> out, Set<String> used, Stats st,
                                         Map<String, byte[]> bridgeClasses) {
        // Re-patching on top of an older patched jar can leave stale bridge copies. Overwrite every
        // embedded bridge that has a canonical counterpart (or is generated) so the current bridge
        // version is the one that will be loaded. Classes without a counterpart are kept: a
        // multi-stage pipeline may still need a bridge embedded by an earlier stage.
        for (String name : new ArrayList<>(out.keySet())) {
            if (!name.endsWith(".class") || !isBridgeArtifact(name)) {
                continue;
            }
            String cls = name.substring(0, name.length() - 6);
            if (bridgeClasses != null && bridgeClasses.containsKey(cls)) {
                out.put(name, bridgeClasses.get(cls));
            } else if (BridgeGenerator.isGenerated(cls)) {
                var regenerated = BridgeGenerator.generate(Set.of(cls));
                if (regenerated.containsKey(cls)) {
                    out.put(name, regenerated.get(cls));
                }
            }
        }
        Set<String> generatedNames = new TreeSet<>();
        for (String name : used) {
            boolean supplied = bridgeClasses != null && bridgeClasses.containsKey(name);
            boolean external = supplied && (!BridgeGenerator.isGenerated(name)
                    || BridgeGenerator.CODEC_DISPATCH.equals(name));
            if (BridgeGenerator.isGenerated(name) && !external) generatedNames.add(name);
        }
        for (var e : BridgeGenerator.generate(generatedNames).entrySet()) {
            out.put(e.getKey() + ".class", e.getValue());
        }
        for (String bridge : used) {
            boolean generated = BridgeGenerator.isGenerated(bridge);
            boolean supplied = bridgeClasses != null && bridgeClasses.containsKey(bridge);
            boolean external = supplied && (!generated
                    || BridgeGenerator.CODEC_DISPATCH.equals(bridge));
            if (generated && !external) continue;
            if (!supplied) {
                throw new IllegalArgumentException("bridge class " + bridge
                        + " is not generated and was not supplied (use --bridge-dir)");
            }
            boolean embedded = false;
            for (var e : bridgeClasses.entrySet()) {
                if (e.getKey().equals(bridge) || e.getKey().startsWith(bridge + "$")) {
                    out.put(e.getKey() + ".class", e.getValue());
                    embedded = true;
                }
            }
            if (!embedded) {
                throw new IllegalArgumentException("compiled bridge class missing: " + bridge);
            }
            st.external.add(bridge);
        }
    }

    /** Renames a method declaration and, optionally, the invokespecial calls that targeted it. */
    /** Replaces a method body with a call to a bridge method (bodyRedirects). */
    private static boolean applyBodyRedirects(ClassNode cn, RuleSet rules, Stats st,
                                              Set<String> used) {
        boolean changed = false;
        for (RuleSet.BodyRedirect r : rules.bodyRedirects) {
            if (!r.owner.equals(cn.name)) {
                continue;
            }
            for (MethodNode mn : cn.methods) {
                if (!mn.name.equals(r.name) || !mn.desc.equals(r.desc)) {
                    continue;
                }
                if (r.keepPrefixBeforeTombstones) {
                    keepPrefixThenCall(cn, mn, r);
                    st.applied.merge(r.id, 1, Integer::sum);
                    recordBridge(st, used, r.bridgeClass);
                    changed = true;
                    continue;
                }
                mn.instructions.clear();
                mn.tryCatchBlocks.clear();
                mn.localVariables = null;
                mn.visibleLocalVariableAnnotations = null;
                mn.invisibleLocalVariableAnnotations = null;
                InsnList il = new InsnList();
                int slot = 0;
                if ((mn.access & Opcodes.ACC_STATIC) == 0) {
                    il.add(new org.objectweb.asm.tree.VarInsnNode(Opcodes.ALOAD, 0));
                    slot = 1;
                }
                for (Type t : Type.getArgumentTypes(mn.desc)) {
                    il.add(new org.objectweb.asm.tree.VarInsnNode(t.getOpcode(Opcodes.ILOAD), slot));
                    slot += t.getSize();
                }
                il.add(new MethodInsnNode(Opcodes.INVOKESTATIC, r.bridgeClass, r.bridgeMethod,
                        r.bridgeDesc, false));
                il.add(new org.objectweb.asm.tree.InsnNode(Opcodes.RETURN));
                mn.instructions.add(il);
                mn.maxStack = 64;
                mn.maxLocals = slot;
                st.applied.merge(r.id, 1, Integer::sum);
                recordBridge(st, used, r.bridgeClass);
                changed = true;
            }
        }
        return changed;
    }

    /** Tombstone stubs live in this package; a reference to one marks the start of removed API use. */
    private static final String TOMBSTONE_PREFIX = "centurybridge/gen/";

    /**
     * Keeps the part of a body that still works and replaces only the tail that calls removed API.
     *
     * <p>The tail is identified by the first reference to a tombstone stub. The cut is a block
     * entry before that reference, never the reference itself: the instructions before it are the
     * argument setup for the removed call, and cutting mid-expression would leave values on the
     * operand stack at a point where earlier branches arrive with nothing.
     *
     * <p>Block entry means "a label some jump targets" first, because that is where the original
     * control flow can still arrive; a bare label in the middle of the tail is only a line-number
     * marker and would keep a statement whose result nobody reads (observed in Mod Menu: cutting at
     * the inner label kept {@code RenderSystem.getRenderSystem()} and its dead store). If the tail
     * block is reached only by fall-through, the nearest plain label is used instead.
     *
     * <p>Three preconditions are checked rather than assumed, because a wrong cut turns into a
     * {@code VerifyError} at runtime instead of an error here: every jump that stays in the method
     * must land before the cut, the retained part must not itself reference a tombstone, and the
     * dropped part must not write a field of this class (that would be a state change being thrown
     * away, which is exactly the p206 defect in a different shape).
     */
    private static void keepPrefixThenCall(ClassNode cn, MethodNode mn, RuleSet.BodyRedirect r) {
        AbstractInsnNode firstTombstone = null;
        for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
            if (referencesTombstone(insn)) {
                firstTombstone = insn;
                break;
            }
        }
        if (firstTombstone == null) {
            throw new IllegalArgumentException(r.id + " (" + cn.name + "." + mn.name
                    + "): keepPrefixBeforeTombstones found no reference to " + TOMBSTONE_PREFIX
                    + "*, so the boundary between kept and replaced code is undefined");
        }
        Set<LabelNode> entries = new HashSet<>();
        for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
            entries.addAll(jumpTargets(insn));
        }
        for (var b : mn.tryCatchBlocks) {
            entries.add(b.handler);
        }
        LabelNode anyLabel = null;
        LabelNode entryLabel = null;
        for (AbstractInsnNode insn = firstTombstone.getPrevious(); insn != null; insn = insn.getPrevious()) {
            if (insn instanceof LabelNode label) {
                if (anyLabel == null) {
                    anyLabel = label;
                }
                if (entries.contains(label)) {
                    entryLabel = label;
                    break;
                }
            }
        }
        LabelNode boundary = entryLabel != null ? entryLabel : anyLabel;
        if (boundary == null) {
            throw new IllegalArgumentException(r.id + " (" + cn.name + "." + mn.name
                    + "): the block with the first tombstone call is not opened by a label, "
                    + "so there is no safe place to cut");
        }
        Set<AbstractInsnNode> retained = new HashSet<>();
        for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != boundary; insn = insn.getNext()) {
            retained.add(insn);
        }
        for (AbstractInsnNode insn : retained) {
            for (LabelNode target : jumpTargets(insn)) {
                if (!retained.contains(target) && target != boundary) {
                    throw new IllegalArgumentException(r.id + " (" + cn.name + "." + mn.name
                            + "): kept code jumps past the cut to " + target
                            + ", which would land inside the replaced tail");
                }
            }
            if (referencesTombstone(insn)) {
                throw new IllegalArgumentException(r.id + " (" + cn.name + "." + mn.name
                        + "): kept code still references " + TOMBSTONE_PREFIX + "*");
            }
        }
        for (AbstractInsnNode insn = boundary; insn != null; insn = insn.getNext()) {
            if (insn instanceof FieldInsnNode f
                    && (f.getOpcode() == Opcodes.PUTFIELD || f.getOpcode() == Opcodes.PUTSTATIC)
                    && f.owner.equals(cn.name)) {
                throw new IllegalArgumentException(r.id + " (" + cn.name + "." + mn.name
                        + "): the replaced tail writes " + f.owner + "." + f.name
                        + ", so cutting it would drop a state change; move the cut or keep the body");
            }
        }
        // Drop the tail. Everything after the boundary goes, boundary stays as the entry point.
        for (AbstractInsnNode insn = boundary.getNext(); insn != null; ) {
            AbstractInsnNode next = insn.getNext();
            mn.instructions.remove(insn);
            insn = next;
        }
        // A handler or range that covered the tail cannot be kept; this method has none, and a
        // silent partial keep would be worse than failing, so record what was dropped.
        List<org.objectweb.asm.tree.TryCatchBlockNode> blocks = mn.tryCatchBlocks;
        for (int i = blocks.size() - 1; i >= 0; i--) {
            var b = blocks.get(i);
            if (!retained.contains(b.start) || !retained.contains(b.end) || !retained.contains(b.handler)) {
                blocks.remove(i);
            }
        }
        mn.localVariables = null;
        mn.visibleLocalVariableAnnotations = null;
        mn.invisibleLocalVariableAnnotations = null;
        InsnList il = new InsnList();
        int slot = 0;
        if ((mn.access & Opcodes.ACC_STATIC) == 0) {
            il.add(new org.objectweb.asm.tree.VarInsnNode(Opcodes.ALOAD, 0));
            slot = 1;
        }
        for (Type t : Type.getArgumentTypes(mn.desc)) {
            il.add(new org.objectweb.asm.tree.VarInsnNode(t.getOpcode(Opcodes.ILOAD), slot));
            slot += t.getSize();
        }
        il.add(new MethodInsnNode(Opcodes.INVOKESTATIC, r.bridgeClass, r.bridgeMethod,
                r.bridgeDesc, false));
        il.add(new org.objectweb.asm.tree.InsnNode(Opcodes.RETURN));
        mn.instructions.insert(boundary, il);
        mn.maxLocals = Math.max(mn.maxLocals, slot);
    }

    private static boolean referencesTombstone(AbstractInsnNode insn) {
        String owner = null;
        if (insn instanceof MethodInsnNode m) {
            owner = m.owner;
        } else if (insn instanceof FieldInsnNode f) {
            owner = f.owner;
        } else if (insn instanceof org.objectweb.asm.tree.TypeInsnNode t) {
            owner = t.desc;
        }
        return owner != null && owner.startsWith(TOMBSTONE_PREFIX);
    }

    private static List<LabelNode> jumpTargets(AbstractInsnNode insn) {
        if (insn instanceof org.objectweb.asm.tree.JumpInsnNode j) {
            return List.of(j.label);
        }
        if (insn instanceof org.objectweb.asm.tree.TableSwitchInsnNode ts) {
            List<LabelNode> out = new ArrayList<>(ts.labels);
            out.add(ts.dflt);
            return out;
        }
        if (insn instanceof org.objectweb.asm.tree.LookupSwitchInsnNode ls) {
            List<LabelNode> out = new ArrayList<>(ls.labels);
            out.add(ls.dflt);
            return out;
        }
        return List.of();
    }

    /** Retargets classes whose old superclass constructor no longer exists to a bridge superclass. */
    private static boolean applySuperclassReplacements(ClassNode cn, RuleSet rules, Stats st,
                                                       Set<String> used) {
        boolean changed = false;
        for (RuleSet.SuperclassReplacement r : rules.superclassReplacements) {
            if (!cn.superName.equals(r.oldSuper)) {
                continue;
            }
            cn.superName = r.newSuper;
            st.applied.merge(r.id, 1, Integer::sum);
            recordBridge(st, used, r.bridgeClass);
            changed = true;
            for (MethodNode mn : cn.methods) {
                for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
                    if (insn instanceof MethodInsnNode m && m.getOpcode() == Opcodes.INVOKESPECIAL
                            && m.owner.equals(r.oldSuper)) {
                        m.owner = r.newSuper;
                    }
                }
            }
        }
        return changed;
    }

    private static boolean applyMethodRenames(ClassNode cn, RuleSet rules, Stats st,
                                              Map<String, String> superOf,
                                              top.mcbridge1201.index.TargetIndex idx) {
        boolean changed = false;
        for (RuleSet.MethodRename rr : rules.methodRenames) {
            if (!"*".equals(rr.owner) && !cn.name.equals(rr.owner)) {
                continue;
            }
            if (rr.onlyIfExtends != null
                    && !extendsType(cn.name, superOf, idx, rr.onlyIfExtends)) {
                continue;
            }
            if (rr.excludeSuper != null) {
                boolean excluded = false;
                for (String superName : rr.excludeSuper.split(",")) {
                    if (superName.trim().equals(cn.superName)) {
                        excluded = true;
                        break;
                    }
                }
                if (excluded) {
                    continue;
                }
            }
            var toRemove = new java.util.ArrayList<MethodNode>();
            for (MethodNode mn : cn.methods) {
                if (!mn.name.equals(rr.oldName) || !mn.desc.equals(rr.oldDesc)) {
                    continue;
                }
                boolean hasNew = false;
                for (MethodNode other : cn.methods) {
                    if (other != mn && other.name.equals(rr.newName) && other.desc.equals(rr.oldDesc)) {
                        hasNew = true;
                        break;
                    }
                }
                if (hasNew) {
                    toRemove.add(mn);
                    st.external.add("dropped duplicate override " + cn.name + "." + rr.oldName);
                    st.applied.merge(rr.id, 1, Integer::sum);
                    changed = true;
                    continue;
                }
                mn.name = rr.newName;
                st.applied.merge(rr.id, 1, Integer::sum);
                changed = true;
                if (rr.rewriteSuperCalls) {
                    for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
                        if (insn instanceof MethodInsnNode m && m.getOpcode() == Opcodes.INVOKESPECIAL
                                && m.name.equals(rr.oldName) && m.desc.equals(rr.oldDesc)) {
                            m.name = rr.newName;
                        }
                    }
                }
            }
            cn.methods.removeAll(toRemove);
        }
        return changed;
    }

    private static byte[] patchClass(byte[] bytes, RuleSet rules,
                                     top.mcbridge1201.index.TargetIndex idx, Stats st,
                                     Set<String> used, Map<String, String> superOf) {
        ClassNode cn = new ClassNode();
        new ClassReader(bytes).accept(cn, 0);
        boolean changed = false;
        boolean framesAffected = false;
        if (applyBodyRedirects(cn, rules, st, used)) {
            changed = true;
            framesAffected = true;
        }
        if (applySuperclassReplacements(cn, rules, st, used)) {
            changed = true;
            framesAffected = true;
        }
        if (applyMethodRenames(cn, rules, st, superOf, idx)) {
            changed = true;
            framesAffected = true;
        }
        if (applyMixinCallbackAdaptations(cn, rules, st)) {
            changed = true;
            framesAffected = true;
        }
        if (applySignatureAdaptations(cn, rules, st)) {
            changed = true;
            framesAffected = true;
        }
        if (applyRegistrationKeys(cn, rules, st)) {
            changed = true;
            framesAffected = true;
        }
        if (applyInsertBeforeCalls(cn, rules, st, used)) {
            changed = true;
            framesAffected = true;
        }
        for (MethodNode mn : cn.methods) {
            InsnList insns = mn.instructions;
            boolean registersHere = callsAny(insns, rules.constructorRegistrationOwner(),
                    rules.constructorRegistrationName());
            for (AbstractInsnNode insn = insns.getFirst(); insn != null; ) {
                AbstractInsnNode next = insn.getNext();
                if (insn instanceof MethodInsnNode m && m.getOpcode() == Opcodes.INVOKESPECIAL
                        && "<init>".equals(m.name)) {
                    RuleSet.ConstructorRedirect r = rules.matchConstructor(m.owner, m.desc);
                    if (r != null && registersHere && r.skipWhenCallsOwner != null) {
                        // `registrationKeys` owns methods that register: it can see the id, this
                        // redirect cannot. Declining here is the skill split, not an accident.
                        r = null;
                    }
                    if (r != null && rewriteConstructor(insns, m, r)) {
                        st.applied.merge(r.id, 1, Integer::sum);
                        recordBridge(st, used, r.bridgeClass);
                        changed = true;
                        framesAffected = true;
                    }
                }
                if (insn instanceof FieldInsnNode f && f.getOpcode() == Opcodes.GETSTATIC) {
                    RuleSet.FieldRedirect r = rules.matchGetStatic(f.owner, f.name, f.desc);
                    if (r != null) {
                        insns.set(insn, new MethodInsnNode(Opcodes.INVOKESTATIC,
                                r.bridgeClass, r.bridgeMethod, r.bridgeDesc, false));
                        st.applied.merge(r.id, 1, Integer::sum);
                        recordBridge(st, used, r.bridgeClass);
                        changed = true;
                        // A field redirect can change the TYPE on the stack (a bridge may return a
                        // supertype - see blockstate-properties, where the old type is deleted).
                        // Leaving the old StackMapTable in place keeps the deleted type named in a
                        // frame, which fails verification even though every instruction is fine.
                        framesAffected = true;
                    }
                } else if (insn instanceof MethodInsnNode m0) {
                    if (System.getenv("MCB_DEBUG_RULES") != null
                            && m0.desc.contains("JsonElement;)Lnet/minecraft/class_2073;")) {
                        System.out.printf("DEBUG invoke %d %s.%s%s%n", m0.getOpcode(), m0.owner, m0.name, m0.desc);
                    }
                    RuleSet.CallSiteAdaptation cs =
                            rules.matchCallSite(m0.owner, m0.name, m0.desc, m0.getOpcode());
                    if (cs != null) {
                        // The callee's arguments were replaced, not just renamed. Keep the old
                        // stack shape and hand it to a javac-compiled bridge.
                        insns.set(insn, new MethodInsnNode(Opcodes.INVOKESTATIC,
                                cs.bridgeClass, cs.bridgeMethod, cs.bridgeDesc, false));
                        st.applied.merge(cs.id, 1, Integer::sum);
                        recordBridge(st, used, cs.bridgeClass);
                        changed = true;
                    } else {
                        RuleSet.MethodRedirect r =
                                rules.matchInvoke(m0.owner, m0.name, m0.desc, m0.getOpcode());
                        if (r != null) {
                            insns.set(insn, new MethodInsnNode(Opcodes.INVOKESTATIC,
                                    r.bridgeClass, r.bridgeMethod, r.bridgeDesc, false));
                            st.applied.merge(r.id, 1, Integer::sum);
                            recordBridge(st, used, r.bridgeClass);
                            if (r.extraBridgeClasses != null) {
                                for (String extra : r.extraBridgeClasses) {
                                    recordBridge(st, used, extra);
                                }
                            }
                            changed = true;
                        }
                    }
                }
                insn = next;
            }
            for (AbstractInsnNode insn = insns.getFirst(); insn != null; insn = insn.getNext()) {
                if (idx != null) {
                    if (insn instanceof MethodInsnNode m && fixKind(m, idx)) {
                        st.applied.merge("constant-kind-fix", 1, Integer::sum);
                        changed = true;
                    }
                    if (fixHandles(insn, idx)) {
                        st.applied.merge("constant-kind-fix-handle", 1, Integer::sum);
                        changed = true;
                    }
                }
                // Handles can carry a call-site adaptation even when no target index was
                // supplied; the rule itself is exact, so it is safe to apply unconditionally.
                if (applyHandleRules(insn, rules, st, used)) {
                    changed = true;
                }
            }
        }
        if (!changed) return bytes;
        // A constructor redirect removes NEW/DUP, so frames must be recomputed.
        ClassWriter cw = framesAffected ? new SafeClassWriter() : new ClassWriter(0);
        cn.accept(cw);
        st.classes++;
        return cw.toByteArray();
    }

    /**
     * Adapts a mixin callback whose target method gained parameters: the callback gains the
     * new parameter slots before {@code CallbackInfo}, and the {@code @Inject(method=...)}
     * string is rewritten to the target version's descriptor.
     */
    private static boolean applyMixinCallbackAdaptations(ClassNode cn, RuleSet rules, Stats st) {
        boolean any = false;
        for (RuleSet.MixinCallbackAdaptation a : rules.mixinAdaptationsFor(cn.name)) {
            for (MethodNode mn : cn.methods) {
                if (!mn.name.equals(a.callbackMethod) || !mn.desc.equals(a.oldCallbackDesc)) continue;
                if (a.replace) {
                    // The callback body only uses `this`; replace the captured target args with
                    // the target version's args and drop the now-stale debug metadata.
                    int oldArgSlots = Type.getArgumentsAndReturnSizes(a.oldCallbackDesc) >> 2;
                    for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
                        if (insn instanceof org.objectweb.asm.tree.VarInsnNode v
                                && v.var >= 1 && v.var < oldArgSlots) {
                            throw new IllegalArgumentException(a.id + ": replace mode cannot be used; "
                                    + "callback reads captured argument slot " + v.var);
                        }
                        if (insn instanceof org.objectweb.asm.tree.IincInsnNode i
                                && i.var >= 1 && i.var < oldArgSlots) {
                            throw new IllegalArgumentException(a.id + ": replace mode cannot be used; "
                                    + "callback increments captured argument slot " + i.var);
                        }
                    }
                    mn.desc = a.newCallbackDesc;
                    mn.maxLocals = Math.max(mn.maxLocals, Type.getArgumentsAndReturnSizes(a.newCallbackDesc) >> 2);
                    mn.parameters = null;
                    mn.localVariables = null;
                } else {
                    int delta = 0;
                    for (String d : a.addedParamDescs) delta += Type.getType(d).getSize();
                    if (delta == 0) continue;
                    shiftLocals(mn, a.insertSlot, delta);
                    mn.desc = a.newCallbackDesc;
                    mn.maxLocals += delta;
                    addMixinParameters(mn, a);
                }
                rewriteInjectTarget(mn, a.oldTargetDescriptor, a.newTargetDescriptor);
                st.applied.merge(a.id, 1, Integer::sum);
                any = true;
            }
        }
        return any;
    }

    private static void addMixinParameters(MethodNode mn, RuleSet.MixinCallbackAdaptation a) {
        if (mn.parameters != null && !mn.parameters.isEmpty()) {
            int at = Math.max(0, mn.parameters.size() - 1); // keep CallbackInfo last
            for (int i = 0; i < a.addedParamDescs.size(); i++) {
                String name = i < a.addedParamNames.size() ? a.addedParamNames.get(i) : "p" + i;
                mn.parameters.add(at + i, new ParameterNode(name, 0));
            }
        }
        if (mn.localVariables != null && !mn.localVariables.isEmpty()) {
            LabelNode start = null;
            LabelNode end = null;
            for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
                if (insn instanceof LabelNode l) {
                    if (start == null) start = l;
                    end = l;
                }
            }
            if (start != null) {
                int slot = a.insertSlot;
                for (int i = 0; i < a.addedParamDescs.size(); i++) {
                    String name = i < a.addedParamNames.size() ? a.addedParamNames.get(i) : "p" + i;
                    String desc = a.addedParamDescs.get(i);
                    mn.localVariables.add(new LocalVariableNode(name, desc, null, start, end, slot));
                    slot += Type.getType(desc).getSize();
                }
            }
        }
    }

    @SuppressWarnings("unchecked")
    private static void rewriteInjectTarget(MethodNode mn, String oldTarget, String newTarget) {
        if (oldTarget == null || newTarget == null) return;
        for (List<AnnotationNode> annotations : Arrays.asList(mn.visibleAnnotations, mn.invisibleAnnotations)) {
            if (annotations == null) continue;
            for (AnnotationNode an : annotations) {
                if (!"Lorg/spongepowered/asm/mixin/injection/Inject;".equals(an.desc) || an.values == null) {
                    continue;
                }
                for (int i = 0; i + 1 < an.values.size(); i += 2) {
                    if (!"method".equals(an.values.get(i))) continue;
                    Object value = an.values.get(i + 1);
                    if (value instanceof List<?> raw) {
                        List<Object> list = (List<Object>) raw;
                        for (int j = 0; j < list.size(); j++) {
                            if (oldTarget.equals(list.get(j))) list.set(j, newTarget);
                        }
                    } else if (value instanceof String s && oldTarget.equals(s)) {
                        an.values.set(i + 1, newTarget);
                    }
                }
            }
        }
    }

    /**
     * Appends a parameter to an override so it keeps overriding the target method, shifting
     * existing locals and forwarding the new argument to the listed calls.
     */
    private static boolean applySignatureAdaptations(ClassNode cn, RuleSet rules, Stats st) {
        boolean any = false;
        for (RuleSet.SignatureAdaptation a : rules.adaptationsFor(cn.name)) {
            for (MethodNode mn : cn.methods) {
                if (!mn.name.equals(a.methodName) || !mn.desc.equals(a.oldDesc)) continue;
                shiftLocals(mn, a.paramSlot, 1);
                mn.desc = a.newDesc;
                mn.maxLocals = Math.max(mn.maxLocals + 1, a.paramSlot + 1);
                for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
                    if (!(insn instanceof MethodInsnNode m)) continue;
                    for (RuleSet.CallRewrite cw : a.callRewrites) {
                        boolean ownerOk = cw.owner == null || cw.owner.equals(m.owner);
                        if (ownerOk && cw.name.equals(m.name) && cw.oldDesc.equals(m.desc)) {
                            m.desc = cw.newDesc;
                            mn.instructions.insertBefore(m,
                                    new org.objectweb.asm.tree.VarInsnNode(Opcodes.ALOAD, a.paramSlot));
                            st.applied.merge(a.id + "/call", 1, Integer::sum);
                            break;
                        }
                    }
                }
                st.applied.merge(a.id, 1, Integer::sum);
                any = true;
            }
        }
        return any;
    }

    /**
     * Injects a registry key into a settings object built without one (1.21.2+ requirement).
     *
     * <p>This is the one rule type that adds a call instead of rewriting one: 1.20.1 code never
     * asked its settings for a registry key, so there is nothing to retarget. The pass is narrow
     * on purpose - it needs, inside one instruction window, a replayable registry load, a
     * replayable id load, the settings constructor and a following register call. An absent call
     * cannot be repaired by guessing where it belonged, so anything outside that shape is left
     * untouched and simply stays broken (which is visible as a missing rule hit).
     *
     * <p>Stack effect of the injected block, starting from {@code [.., settings]}:
     * {@code DUP, <registry>, INVOKEVIRTUAL registryKey(), <id>, INVOKESTATIC of, INVOKEVIRTUAL
     * setter, POP} leaves {@code [.., keyedSettings]} - the original settings instance is dropped
     * and the setter's return value takes its place.
     */
    private static boolean applyRegistrationKeys(ClassNode cn, RuleSet rules, Stats st) {
        if (rules.registrationKeys.isEmpty()) {
            return false;
        }
        boolean any = false;
        for (MethodNode mn : cn.methods) {
            InsnList insns = mn.instructions;
            for (AbstractInsnNode insn = insns.getFirst(); insn != null; insn = insn.getNext()) {
                if (!(insn instanceof MethodInsnNode m) || m.getOpcode() != Opcodes.INVOKESPECIAL
                        || !"<init>".equals(m.name)) {
                    continue;
                }
                for (RuleSet.RegistrationKey r : rules.registrationKeys) {
                    if (!r.settingsClass.equals(m.owner) || !r.settingsCtorDesc.equals(m.desc)) {
                        continue;
                    }
                    AbstractInsnNode idLoad = replayableLoadBefore(insn, 1);
                    // The registry load is the next replayable load *before the id*, so it is the
                    // first one when counting back from the id load itself.
                    AbstractInsnNode regLoad = idLoad == null ? null : replayableLoadBefore(idLoad, 1);
                    if (regLoad == null || idLoad == null) {
                        continue;
                    }
                    int window = r.maxDistance > 0 ? r.maxDistance : 40;
                    if (!registerCallFollows(insn, r, window)) {
                        continue;
                    }
                    InsnList inject = new InsnList();
                    inject.add(new InsnNode(Opcodes.DUP));
                    inject.add(cloneLoad(regLoad));
                    inject.add(new MethodInsnNode(Opcodes.INVOKEVIRTUAL, r.registryKeyOwner,
                            r.registryKeyName, r.registryKeyDesc, false));
                    inject.add(cloneLoad(idLoad));
                    inject.add(new MethodInsnNode(Opcodes.INVOKESTATIC, r.keyFactoryOwner,
                            r.keyFactoryName, r.keyFactoryDesc, false));
                    inject.add(new MethodInsnNode(Opcodes.INVOKEVIRTUAL, r.setterOwner,
                            r.setterName, r.setterDesc, false));
                    inject.add(new InsnNode(Opcodes.POP));
                    insns.insert(insn, inject);
                    st.applied.merge(r.id, 1, Integer::sum);
                    any = true;
                    break;
                }
            }
        }
        return any;
    }

    /**
     * Walks backwards from {@code from} and returns the {@code nth} replayable load, skipping the
     * {@code NEW}/{@code DUP} pair that belongs to the constructor being inspected. Only loads that
     * can be repeated without side effects count: a getstatic, a getfield or an aload.
     */
    private static AbstractInsnNode replayableLoadBefore(AbstractInsnNode from, int nth) {
        int seen = 0;
        for (AbstractInsnNode cur = from.getPrevious(); cur != null; cur = cur.getPrevious()) {
            int op = cur.getOpcode();
            if (op == Opcodes.NEW || op == Opcodes.DUP || op == Opcodes.DUP_X1
                    || op == Opcodes.DUP_X2 || op == Opcodes.SWAP) {
                continue;
            }
            boolean load = (cur instanceof FieldInsnNode f && f.getOpcode() == Opcodes.GETSTATIC)
                    || (cur instanceof FieldInsnNode f2 && f2.getOpcode() == Opcodes.GETFIELD)
                    || (cur instanceof VarInsnNode v && v.getOpcode() == Opcodes.ALOAD);
            if (!load) {
                continue;
            }
            if (++seen == nth) {
                return cur;
            }
        }
        return null;
    }

    private static AbstractInsnNode cloneLoad(AbstractInsnNode load) {
        if (load instanceof FieldInsnNode f) {
            return new FieldInsnNode(f.getOpcode(), f.owner, f.name, f.desc);
        }
        VarInsnNode v = (VarInsnNode) load;
        return new VarInsnNode(v.getOpcode(), v.var);
    }

    private static boolean registerCallFollows(AbstractInsnNode from, RuleSet.RegistrationKey r,
                                               int window) {
        int seen = 0;
        for (AbstractInsnNode cur = from.getNext(); cur != null && seen < window;
                cur = cur.getNext(), seen++) {
            if (cur instanceof MethodInsnNode m && m.getOpcode() == Opcodes.INVOKESTATIC
                    && r.registerOwner.equals(m.owner) && r.registerName.equals(m.name)) {
                return true;
            }
            if (cur instanceof LabelNode) {
                return false; // a branch target means the window is no longer one straight block
            }
        }
        return false;
    }

    /** True when this method contains a call to the given owner/name (any invoke kind). */
    private static boolean callsAny(InsnList insns, String owner, String name) {
        if (owner == null || name == null) {
            return false;
        }
        for (AbstractInsnNode insn = insns.getFirst(); insn != null; insn = insn.getNext()) {
            if (insn instanceof MethodInsnNode m && owner.equals(m.owner) && name.equals(m.name)) {
                return true;
            }
        }
        return false;
    }

    /**
     * Inserts a bridge call immediately before (or instead of) each matched call.
     *
     * <p>Two-pass: matches are collected, then applied. Inserting while walking would feed the
     * freshly inserted INVOKESTATIC back into the same traversal, and a method with two matching
     * sites would produce four insertions.
     *
     * <p>A rule may be scoped to one class/method. That is not a nicety: the bridge arguments come
     * from local slots, and the same callee in another class has different locals. Measured on
     * ironchests, an unscoped `Supplier.get` rule fired 32 times while exactly one of those sites
     * actually had (Registry, Identifier) in locals 0 and 1 (runs/p263) - the other 31 would have
     * produced calls that fail verification.
     */
    private static boolean applyInsertBeforeCalls(ClassNode cn, RuleSet rules, Stats st,
                                                 Set<String> used) {
        if (rules.insertBeforeCalls.isEmpty()) {
            return false;
        }
        boolean any = false;
        for (MethodNode mn : cn.methods) {
            List<Object[]> hits = new ArrayList<>();
            for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null;
                    insn = insn.getNext()) {
                if (!(insn instanceof MethodInsnNode m)) {
                    continue;
                }
                for (RuleSet.InsertBeforeCall r : rules.insertBeforeCalls) {
                    if (r.loadLocal < 0 || !ruleAppliesTo(r, cn, mn)) {
                        continue;
                    }
                    if (!r.matchOwner.equals(m.owner) || !r.matchName.equals(m.name)
                            || !r.matchDesc.equals(m.desc)) {
                        continue;
                    }
                    if (r.matchOpcode != 0 && r.matchOpcode != m.getOpcode()) {
                        continue;
                    }
                    hits.add(new Object[]{m, r});
                    st.applied.merge(r.id, 1, Integer::sum);
                    any = true;
                    break;
                }
            }
            for (Object[] hit : hits) {
                MethodInsnNode m = (MethodInsnNode) hit[0];
                RuleSet.InsertBeforeCall r = (RuleSet.InsertBeforeCall) hit[1];
                boolean replaces = r.replaceMethod != null && !r.replaceMethod.isBlank();
                int loadOpcode = "iload".equals(r.loadKind) ? Opcodes.ILOAD : Opcodes.ALOAD;
                InsnList inject = new InsnList();
                inject.add(new VarInsnNode(loadOpcode, r.loadLocal));
                for (int extra : r.loadLocals) {
                    inject.add(new VarInsnNode(loadOpcode, extra));
                }
                if (replaces) {
                    // Arguments first, then swap the callee. The reverse order detaches the anchor
                    // node and insertBefore(hit, ...) throws.
                    mn.instructions.insertBefore(m, inject);
                    mn.instructions.set(m, new MethodInsnNode(Opcodes.INVOKESTATIC,
                            r.bridgeClass, r.replaceMethod, r.replaceDesc, false));
                } else {
                    inject.add(new MethodInsnNode(Opcodes.INVOKESTATIC, r.bridgeClass,
                            r.bridgeMethod, r.bridgeDesc, false));
                    mn.instructions.insertBefore(m, inject);
                }
                // Without this the jar calls a bridge it does not contain.
                recordBridge(st, used, r.bridgeClass);
            }
        }
        return any;
    }

    /** Scoped rules only apply to their declared class/method; unscoped rules apply everywhere. */
    private static boolean ruleAppliesTo(RuleSet.InsertBeforeCall r, ClassNode cn, MethodNode mn) {
        if (r.onlyInClass == null || r.onlyInClass.isBlank()) {
            return true;
        }
        return r.onlyInClass.equals(cn.name)
                && (r.onlyInMethodName == null || r.onlyInMethodName.equals(mn.name))
                && (r.onlyInMethodDesc == null || r.onlyInMethodDesc.equals(mn.desc));
    }

    private static void shiftLocals(MethodNode mn, int fromSlot, int delta) {
        for (AbstractInsnNode insn = mn.instructions.getFirst(); insn != null; insn = insn.getNext()) {
            if (insn instanceof org.objectweb.asm.tree.VarInsnNode v && v.var >= fromSlot) {
                v.var += delta;
            } else if (insn instanceof org.objectweb.asm.tree.IincInsnNode i && i.var >= fromSlot) {
                i.var += delta;
            }
        }
        if (mn.localVariables != null) {
            for (var lv : mn.localVariables) {
                if (lv.index >= fromSlot) lv.index += delta;
            }
        }
    }

    /**
     * Rewrites {@code NEW X; DUP; <pure pushes>; INVOKESPECIAL X.<init>} into
     * {@code <pure pushes>; INVOKESTATIC bridge}. Only used when the constructor became
     * private and a public factory exists (Identifier in 1.21).
     */
    private static boolean rewriteConstructor(InsnList insns, MethodInsnNode call,
                                              RuleSet.ConstructorRedirect r) {
        return rewriteConstructorStrict(insns, call, r) || rewriteConstructorLoose(insns, call, r);
    }

    private static boolean rewriteConstructorStrict(InsnList insns, MethodInsnNode call,
                                                    RuleSet.ConstructorRedirect r) {
        // walk back over the argument pushes to the DUP that follows NEW
        AbstractInsnNode dup = null;
        for (AbstractInsnNode p = call.getPrevious(); p != null; p = p.getPrevious()) {
            if (p instanceof org.objectweb.asm.tree.LabelNode
                    || p instanceof org.objectweb.asm.tree.JumpInsnNode) {
                return false; // control flow between allocation and call: do not touch
            }
            if (p instanceof org.objectweb.asm.tree.MethodInsnNode) return false;
            if (p instanceof FieldInsnNode f) {
                if (f.getOpcode() != Opcodes.GETSTATIC) return false;
                continue;
            }
            if (p instanceof org.objectweb.asm.tree.InsnNode i && i.getOpcode() == Opcodes.DUP) {
                dup = p;
                break;
            }
            if (!isPurePush(p.getOpcode())) return false;
        }
        if (dup == null) return rewriteConstructorLoose(insns, call, r);
        AbstractInsnNode newInsn = dup.getPrevious();
        if (!(newInsn instanceof org.objectweb.asm.tree.TypeInsnNode t)
                || t.getOpcode() != Opcodes.NEW || !t.desc.equals(r.owner)) {
            return false;
        }
        insns.remove(newInsn);
        insns.remove(dup);
        insns.set(call, new MethodInsnNode(Opcodes.INVOKESTATIC, r.bridgeClass, r.bridgeMethod,
                r.bridgeDesc, false));
        return true;
    }

    /**
     * Loose variant for argument lists that contain ordinary method calls (e.g. getWidth()).
     * It only needs the NEW of the redirected class and its DUP; the argument computation is left
     * untouched. Control flow (labels/jumps) between the allocation and the constructor still aborts
     * the rewrite, so the object reference cannot escape on another path.
     */
    private static boolean rewriteConstructorLoose(InsnList insns, MethodInsnNode call,
                                                   RuleSet.ConstructorRedirect r) {
        for (AbstractInsnNode p = call.getPrevious(); p != null; p = p.getPrevious()) {
            if (p instanceof org.objectweb.asm.tree.JumpInsnNode) {
                return false;
            }
            if (p instanceof org.objectweb.asm.tree.LabelNode
                    || p instanceof org.objectweb.asm.tree.LineNumberNode) {
                continue;
            }
            if (p instanceof org.objectweb.asm.tree.TypeInsnNode t
                    && t.getOpcode() == Opcodes.NEW && t.desc.equals(r.owner)) {
                AbstractInsnNode after = t.getNext();
                while (after != null && (after instanceof org.objectweb.asm.tree.LabelNode
                        || after instanceof org.objectweb.asm.tree.LineNumberNode)) {
                    after = after.getNext();
                }
                if (after != null && after.getOpcode() == Opcodes.DUP) {
                    insns.remove(t);
                    insns.remove(after);
                    insns.set(call, new MethodInsnNode(Opcodes.INVOKESTATIC, r.bridgeClass,
                            r.bridgeMethod, r.bridgeDesc, false));
                    return true;
                }
                return false;
            }
        }
        return false;
    }

    private static boolean isPurePush(int opcode) {
        return switch (opcode) {
            case Opcodes.ALOAD, Opcodes.ILOAD, Opcodes.LLOAD, Opcodes.FLOAD, Opcodes.DLOAD,
                 Opcodes.LDC, Opcodes.ACONST_NULL, Opcodes.ICONST_M1, Opcodes.ICONST_0, Opcodes.ICONST_1,
                 Opcodes.ICONST_2, Opcodes.ICONST_3, Opcodes.ICONST_4, Opcodes.ICONST_5,
                 Opcodes.LCONST_0, Opcodes.LCONST_1, Opcodes.FCONST_0, Opcodes.FCONST_1, Opcodes.FCONST_2,
                 Opcodes.DCONST_0, Opcodes.DCONST_1, Opcodes.BIPUSH, Opcodes.SIPUSH -> true;
            default -> false;
        };
    }

    /** Frames are recomputed without resolving game types (not on this tool's classpath). */
    private static final class SafeClassWriter extends ClassWriter {
        SafeClassWriter() {
            super(ClassWriter.COMPUTE_FRAMES | ClassWriter.COMPUTE_MAXS);
        }

        @Override
        protected String getCommonSuperClass(String type1, String type2) {
            return "java/lang/Object";
        }
    }

    private static boolean fixKind(MethodInsnNode m, top.mcbridge1201.index.TargetIndex idx) {
        var info = idx.classes.get(m.owner);
        if (info == null) return false;
        int op = m.getOpcode();
        if (info.isInterface) {
            if (op == Opcodes.INVOKESTATIC && !m.itf) {
                m.itf = true;
                return true;
            }
            if (op == Opcodes.INVOKEVIRTUAL) {
                m.setOpcode(Opcodes.INVOKEINTERFACE);
                m.itf = true;
                return true;
            }
        } else if (m.itf && op != Opcodes.INVOKEINTERFACE) {
            m.itf = false;
            return true;
        }
        return false;
    }

    /**
     * Method handles carry their own kind bit; a REF_invokeStatic on an interface also needs
     * an InterfaceMethodref (observed in a MethodHandle bootstrap argument:
     * {@code ShapeTypes.decode} referenced {@code DataResult.success} through a handle).
     */
    /**
     * A method reference can also be a lambda implementation handle rather than a direct
     * instruction (observed: CenturyBridge's tombstone {@code t6(JsonElement)} was passed as a
     * MethodHandle to ResourcefulLib's passthrough). Handle matches are redirected like calls.
     */
    private static boolean applyHandleRules(AbstractInsnNode insn, RuleSet rules, Stats st,
                                            Set<String> used) {
        if (insn instanceof org.objectweb.asm.tree.InvokeDynamicInsnNode indy) {
            boolean any = false;
            for (int i = 0; i < indy.bsmArgs.length; i++) {
                if (indy.bsmArgs[i] instanceof org.objectweb.asm.Handle h) {
                    var fixed = redirectHandle(h, rules, st, used);
                    if (fixed != null) {
                        indy.bsmArgs[i] = fixed;
                        any = true;
                    }
                }
            }
            return any;
        }
        if (insn instanceof org.objectweb.asm.tree.LdcInsnNode ldc
                && ldc.cst instanceof org.objectweb.asm.Handle h) {
            var fixed = redirectHandle(h, rules, st, used);
            if (fixed != null) {
                ldc.cst = fixed;
                return true;
            }
        }
        return false;
    }

    private static org.objectweb.asm.Handle redirectHandle(org.objectweb.asm.Handle h, RuleSet rules,
                                                           Stats st, Set<String> used) {
        int opcode = h.getTag() == Opcodes.H_INVOKESTATIC ? Opcodes.INVOKESTATIC
                : h.getTag() == Opcodes.H_INVOKEVIRTUAL ? Opcodes.INVOKEVIRTUAL : 0;
        if (opcode == 0) return null;
        RuleSet.CallSiteAdaptation cs = rules.matchCallSite(h.getOwner(), h.getName(), h.getDesc(), opcode);
        if (cs != null) {
            st.applied.merge(cs.id, 1, Integer::sum);
            recordBridge(st, used, cs.bridgeClass);
            return new org.objectweb.asm.Handle(Opcodes.H_INVOKESTATIC, cs.bridgeClass, cs.bridgeMethod,
                    cs.bridgeDesc, false);
        }
        RuleSet.MethodRedirect r = rules.matchInvoke(h.getOwner(), h.getName(), h.getDesc(), opcode);
        if (r == null) return null;
        st.applied.merge(r.id, 1, Integer::sum);
        recordBridge(st, used, r.bridgeClass);
        return new org.objectweb.asm.Handle(Opcodes.H_INVOKESTATIC, r.bridgeClass, r.bridgeMethod,
                r.bridgeDesc, false);
    }

    private static void recordBridge(Stats st, Set<String> used, String bridgeClass) {
        st.bridges.add(bridgeClass);
        used.add(bridgeClass);
    }

    private static boolean fixHandles(AbstractInsnNode insn, top.mcbridge1201.index.TargetIndex idx) {
        if (insn instanceof org.objectweb.asm.tree.LdcInsnNode ldc) {
            Object v = ldc.cst;
            if (v instanceof org.objectweb.asm.Handle h) {
                var fixed = fixHandle(h, idx);
                if (fixed != null) {
                    ldc.cst = fixed;
                    return true;
                }
            }
        } else if (insn instanceof org.objectweb.asm.tree.InvokeDynamicInsnNode indy) {
            boolean any = false;
            for (int i = 0; i < indy.bsmArgs.length; i++) {
                if (indy.bsmArgs[i] instanceof org.objectweb.asm.Handle h) {
                    var fixed = fixHandle(h, idx);
                    if (fixed != null) {
                        indy.bsmArgs[i] = fixed;
                        any = true;
                    }
                }
            }
            return any;
        }
        return false;
    }

    private static org.objectweb.asm.Handle fixHandle(org.objectweb.asm.Handle h,
                                                      top.mcbridge1201.index.TargetIndex idx) {
        var info = idx.classes.get(h.getOwner());
        if (info == null || !info.isInterface) return null;
        if (h.getTag() == Opcodes.H_INVOKESTATIC && !h.isInterface()) {
            return new org.objectweb.asm.Handle(h.getTag(), h.getOwner(), h.getName(), h.getDesc(), true);
        }
        return null;
    }

    /** Removes explicitly degraded mixin entries from a config (recorded, never silent). */
    private static byte[] stripMixinConfig(byte[] json, RuleSet.MixinStrip strip, Stats st) {
        com.google.gson.JsonObject o;
        try {
            o = com.google.gson.JsonParser.parseString(new String(json, java.nio.charset.StandardCharsets.UTF_8)).getAsJsonObject();
        } catch (RuntimeException ex) {
            return json;
        }
        for (String side : new String[]{"mixins", "client", "server"}) {
            if (!o.has(side) || !o.get(side).isJsonArray()) continue;
            var arr = o.getAsJsonArray(side);
            for (int i = arr.size() - 1; i >= 0; i--) {
                String cls = arr.get(i).getAsString();
                if (strip.classes.contains(cls)) {
                    arr.remove(i);
                    st.applied.merge(strip.id, 1, Integer::sum);
                }
            }
        }
        return new com.google.gson.Gson().toJson(o).getBytes(java.nio.charset.StandardCharsets.UTF_8);
    }

    /** Rewrites a Mixin refmap entry that pins an old target descriptor. */
    private static byte[] patchRefmap(byte[] json, List<RuleSet.MixinCallbackAdaptation> adaptations, Stats st) {
        com.google.gson.JsonObject root;
        try {
            root = com.google.gson.JsonParser.parseString(
                    new String(json, java.nio.charset.StandardCharsets.UTF_8)).getAsJsonObject();
        } catch (RuntimeException ex) {
            throw new IllegalArgumentException("invalid mixin refmap JSON", ex);
        }
        com.google.gson.JsonObject mappings = root.getAsJsonObject("mappings");
        if (mappings == null) throw new IllegalArgumentException("mixin refmap has no 'mappings' object");
        for (RuleSet.MixinCallbackAdaptation a : adaptations) {
            if (a.refmapKey == null || a.refmapValue == null) continue;
            com.google.gson.JsonObject mixin = mappings.getAsJsonObject(a.mixinClass);
            if (mixin == null) {
                throw new IllegalArgumentException("refmap has no entry for mixin " + a.mixinClass);
            }
            mixin.addProperty(a.refmapKey, a.refmapValue);
            st.applied.merge(a.id + "/refmap", 1, Integer::sum);
        }
        return new com.google.gson.Gson().toJson(root).getBytes(java.nio.charset.StandardCharsets.UTF_8);
    }

    private static boolean looksLikeZip(byte[] b) {
        return b.length > 4 && b[0] == 'P' && b[1] == 'K';
    }

    private static Map<String, byte[]> readZip(byte[] bytes) {
        Map<String, byte[]> out = new LinkedHashMap<>();
        try (ZipInputStream zin = new ZipInputStream(new ByteArrayInputStream(bytes))) {
            ZipEntry e;
            while ((e = zin.getNextEntry()) != null) {
                if (e.isDirectory()) continue;
                out.put(e.getName(), readAll(zin));
            }
        } catch (IOException ex) {
            throw new RuntimeException(ex);
        }
        return out;
    }

    private static byte[] writeZipBytes(Map<String, byte[]> entries) {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        try (ZipOutputStream zos = new ZipOutputStream(bos)) {
            for (var e : entries.entrySet()) {
                ZipEntry ze = new ZipEntry(e.getKey());
                ze.setTime(0L);
                zos.putNextEntry(ze);
                zos.write(e.getValue());
                zos.closeEntry();
            }
        } catch (IOException ex) {
            throw new RuntimeException(ex);
        }
        return bos.toByteArray();
    }

    private static void writeZip(Map<String, byte[]> entries, Path out) throws IOException {
        try (ZipOutputStream zos = new ZipOutputStream(new BufferedOutputStream(Files.newOutputStream(out)))) {
            for (var e : entries.entrySet()) {
                ZipEntry ze = new ZipEntry(e.getKey());
                ze.setTime(0L);
                zos.putNextEntry(ze);
                zos.write(e.getValue());
                zos.closeEntry();
            }
            zos.finish();
        }
    }

    private static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        in.transferTo(bos);
        return bos.toByteArray();
    }
}
