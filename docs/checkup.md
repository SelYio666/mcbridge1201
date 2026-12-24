# MCBridge 只读体检

这是源码分支的离线预览。用 Python 3.10 或更高版本在仓库根目录执行，使用标准库。默认向标准输出写 UTF-8 文本，程序不会创建实例、调用启动器、修改玩家文件或上传结果。

## 先看历史对照

```sh
python -B tools/checkup.py --demo
python -B tools/checkup.py --demo --format json
python -B tools/checkup.py --demo --format html > checkup.html
```

在新的输出位置保存报告，避免覆盖已有文件。Windows 可在 PowerShell 7.4 及以上或命令提示符执行重定向。旧版 PowerShell 可用 `cmd /d /c "python -B tools/checkup.py --demo --format html > checkup.html"` 保留 UTF-8 字节。

演示中并排展示两组**独立证据**。静态计划和存档实验没有共同的整合包身份。演示模式固定两个输入的 SHA-256，禁止混入外部输入。

- [p0 静态计划](../runs/p0-fabric-target/plan.json)保留原始汇总。10 个文件中 5 个静态阻断、5 个加载器不匹配，复算静态正常 0 个。原汇总曾把后 5 个计为正常。
- [V07 提取读数](../fixtures/checkup/observations.json)来自本地自建实验的主世界区块 (0, 0)。10 项中 4 项有差异、3 项受检字段相符、3 项待完工。独立比较名称、损耗、附魔、数量和机器中途库存。每个样例对应的目标世界有 529 个完整区块，其中 480 个仍为旧格式。这里不能推算全世界损失或保留率。

读数展示的是已保存的观测值。程序不直接解析世界、重跑 Minecraft 或验证存档中的所有数据。电炉对照只适用于此处每块沙子产出一块玻璃、初始中途库存为空的实验。

## 使用自己的静态计划或游戏目录

```sh
python -B tools/checkup.py --root "D:/Games/.minecraft"
python -B tools/checkup.py --plan runs/p0-fabric-target/plan.json
python -B tools/checkup.py --readings fixtures/checkup/observations.json --format html > readings.html
```

这些参数可以合用，各项独立显示。工具不会根据名字推定不同来源的证据来自同一世界。请使用没有上级跳转段或目录链接的普通本地路径。原始输出只包含目录相对名称和模组文件名等信息。名称仍可能识别私人实例，分享前请自行核对。

### 查官方新版（联网，可选）

很多模组作者已经发布了 1.21.1 版。换上新版就行，不需要迁移。只需要 Python，不需要 Java 和静态计划：

```sh
python -B tools/checkup_upgrades.py --mods "D:/Games/实例副本/mods" --out upgrades.json
python -B tools/checkup.py --upgrades upgrades.json
```

单独使用时只分"换官方新版"和"没有官方新版"两类，结论保持待核实。已有静态计划时，加上 `--plan plan.json` 得到下面的四类：

- `checkup_upgrades.py` 只向 Modrinth 发送每个 jar 的 SHA-512，不上传文件和路径。它只写 `--out` 指定的文件，不改模组目录。默认目标是 Fabric 1.21.1，可用 `--minecraft`、`--loader` 修改。
- `checkup.py` 本身仍不联网。它按 SHA-256 把查询结果对到静态计划的每一行，目标版本不一致就拒绝读取。
- 每个模组分为四类：**换官方新版**（Modrinth 上有目标版本）、**需要处理**（没有新版，且静态阻断或加载器不匹配）、**可以先试**（没有新版，但静态正常）、**未查询**。"需要处理"排在最前面。
- 有官方新版的静态阻断不再导致"暂停迁移"。只要还剩"需要处理"或"未查询"的阻断项，结论仍是暂停。
- "有官方新版"只说明作者发布了标明支持目标版本的文件，不代表新版保留旧存档里的数据。换版前仍要先备份，在副本里核对。
- 实测：Fabulously Optimized 5.4.1（48 个模组）静态阻断 43 个，查官方新版后需要处理的只剩 3 个。
- 如果实例来自 Modrinth 整合包，加 `--pack <整合包名称>`，例如 `--pack fabulously-optimized`。工具会下载该整合包在目标版本的最新一版，只读取其中的模组清单，然后标出作者去掉了哪些模组、新增了哪些模组。工具不判断谁替代了谁。
- 实测同一整合包：需要处理的 3 个，作者在 6.5.0 都去掉了，改用 Cubes Without Borders 和 Paginated Advancements 替代，或者直接不要。另有 Indium 和 Fadeless 虽有官方新版，作者也去掉了。

### 目录判断

只检查根目录与 `versions/<目录名>` 两处的 `mods`、`saves` 和同名版本标记。至少有一个目录标记或版本描述文件就列入候选。不会联机查版本，不读取账户、配置、存档或 JAR。版本名称不需要符合官方命名。启动器的可启动版本列表保持原逻辑。

- 只有一侧同时存在两个目录就标注全局或独立候选。两侧都有则标冲突，两侧都不完备则待核实。
- 同时列出多个实例时不自动选定。遇到符号链接、Windows 目录联接或不可访问路径就阻止对应判断。输入本身为链接则拒绝读取。
- 目录存在不能证明启动器实际使用它。先在启动器确认游戏目录，再选择要检查的副本。扫描仅适合静止的本地目录，不提供运行第三方模组所需的安全隔离。

### 输入和输出约定

- 静态输入为 `analyze` 的 `0.1-draft` 文件。逐行复算，每个文件只进入一个主类。沿用 Analyzer 已决出的优先级，加载器不符、静态阻断、缺命名空间索引、缺依赖分别计数。只有明确的 `clean_static` 才能进入静态正常。异常或未识别记录归未知。整个静态计划即使全部正常也不能证明能进世界。
- 实验输入为 `mcbridge.readings/1`。参考随附样例。每个案例需有唯一编号、位置、来源与目标区域指纹、覆盖范围。两种读数分别是固定槽位的物品投影和限定配方的电炉记录。物品数组按顺序为标识、数量、名称、损耗和附魔表，位置以槽号为序。历史读数只投影测试覆盖的字段。缺首批基准时保持待核实，不把占位当作保留。
- 统一记录为 `mcbridge.checkup/1`。程序保存输入文件 SHA-256，目录只对有序的候选清单计算指纹，未对真实目录内容做快照。HTML 内嵌同一份 JSON，可以离线展开。输入指纹用于复查读数来源，不能认证用户提供数据的真实性。
- 总结论只有暂停、待核实、仅部分核对。实测差异、静态阻断、加载器不符或受阻路径优先提示暂停。进程退出码 0 只表示报告生成成功。CI 需要读取 JSON 中的 `conclusion` 和分项，不能把退出码当作升级许可。
- 原始实验的两份导出文件指纹记录在样例的 `provenance`。仓库内只保留对照用的字段和区域指纹。原始实验世界不随源码提供。

## 回归验证

```sh
python -B tools/test_checkup.py
gradle -p java test --tests "*StaticSummaryTest"
```

第一行使用临时目录和固定读数测试。第二行需要 JDK 21 和项目 Gradle 环境，在测试中生成纯合成类文件，验证正式 Java 分析命令的汇总。历史 p0 计划文件必须保持原样。
