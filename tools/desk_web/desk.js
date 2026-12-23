"use strict";
const $ = id => document.getElementById(id);
const key = "mcbridge.session";
const token = location.hash.slice(1) || sessionStorage.getItem(key) || "";
history.replaceState(null, "", "/");
if (token) sessionStorage.setItem(key, token);
let mode = "check", phase = "setup", busy = false, closed = false, pending = false, picking = false;
let plan = null, since = 0;
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function warn(text = "") {
  $("warning").textContent = text;
  $("warning").hidden = !text;
  if (text) $("warning").scrollIntoView({block:"nearest"});
}
async function api(action, input = {}) {
  const res = await fetch("/api/" + action, {
    method:"POST", headers:{"Content-Type":"application/json", "X-MCBridge":token},
    body:JSON.stringify(input), cache:"no-store", credentials:"omit"
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "连接失败，请重新打开程序。");
  return data;
}
function connected(value) {
  $("connection").textContent = value ? "本机运行" : "已断开";
  $("connection").classList.toggle("up", value);
}
function controls(lock) {
  for (const el of document.querySelectorAll("button,input,textarea,select")) {
    el.disabled = lock || el.dataset.locked === "yes";
  }
}
function show(page, step) {
  phase = page;
  for (const id of ["setup","busy","review","results"]) $(id).hidden = page !== id;
  Array.from($("steps").children).forEach((li, i) => {
    if (i === step) li.setAttribute("aria-current","step");
    else li.removeAttribute("aria-current");
    li.classList.toggle("done", i < step);
  });
  const restoring = mode === "restore";
  $("check").setAttribute("aria-pressed", String(!restoring));
  $("restore").setAttribute("aria-pressed", String(restoring));
  $("title").textContent = restoring ? "从快照恢复到新目录" : "核对升级前后的变化";
  $("subtitle").textContent = restoring ? "校验备份并还原一份独立副本。不会覆盖当前进度。"
    : "选择两个已有的游戏目录，检查模组缺口和存档里的物品差异。";
  controls(busy || closed);
  window.scrollTo(0,0);
}
function updateOutput() {
  const restore = mode === "restore";
  const active = restore || $("backup").checked;
  $("outputField").hidden = !active;
  $("output").required = active;
  $("modeNote").textContent = active ? "先估算空间，确认后才写入。" : "默认只读，先关闭游戏和服务器。";
  $("backupNote").textContent = restore ? "选择已有的存放目录。恢复件会放入新建的子目录。"
      : active ? "将复制所选旧版目录的全部文件，分别创建快照、旧版对照和试验副本。"
      : "关闭时不创建副本。开启后会先估算空间，确认后再复制。";
}
function setup(which) {
  if (busy || closed) return;
  mode = which;
  const restoring = which === "restore";
  $("shutdownPanel").hidden = $("instances").hidden = $("example").hidden = $("toggle").hidden = restoring;
  $("recovery").hidden = $("outputHeading").hidden = !restoring;
  $("source").required = $("target").required = !restoring;
  $("archive").required = restoring;
  $("prepare").textContent = restoring ? "校验快照 →" : "检查目录 →";
  warn();
  updateOutput();
  show("setup",0);
}
function line(label, value) {
  const el = node("div",undefined,"line");
  el.append(node("b",label),node("code",value));
  return el;
}
function bytes(n) {
  let i = 0;
  while (n >= 1024 && i < 4) {n /= 1024; i++;}
  return n.toFixed(i ? 2 : 0) + " " + ["B","KiB","MiB","GiB","TiB"][i];
}
function numbers(items) {
  const box = node("div",undefined,"numbers");
  for (const [caption,n,alert] of items) {
    const tile = node("div",undefined,alert && n ? "attention":"");
    tile.append(node("b",n),node("span",caption));
    box.append(tile);
  }
  return box;
}
function option(id, title, checked) {
  const box = node("div",undefined,"group");
  const label = node("label");
  const input = node("input");
  input.type = "checkbox"; input.id = id; input.checked = checked;
  label.append(input,title);
  box.append(label);
  return box;
}
function worldPicker(side, title) {
  const box = node("div",undefined,"field");
  const label = node("label",title), select = node("select");
  select.id = label.htmlFor = side+"World";
  const paths = plan[side].worlds;
  if (paths.length > 1) select.add(new Option("请选择一个世界",""));
  for (const path of paths) select.add(new Option(path === "." ? "当前世界目录" : path, path));
  box.append(label, select);
  return box;
}
function review(data) {
  plan = data;
  mode = data.mode;
  const restoring = mode === "restore";
  const body = $("choices");
  body.replaceChildren(node("h2",restoring ? "核对恢复位置" : "确认检查范围"));
  if (restoring) body.append(line("快照目录",data.source));
  else {
    body.append(line("旧版目录",data.source.path), line("目标目录",data.target.path));
    if (data.hasMods) {
      const group = option("useMods","对照双端模组清单（源 mods ↔ 目标 mods）",true);
      group.append(node("p",data.sourcePack && data.targetPack
        ? "将使用两份整合包清单核对项目、版本和文件哈希。"
        : "将比较顶层 JAR。没有双端整合包清单时，同名文件只列为候选。"));
      body.append(group);
    } else body.append(node("p",data.hasPreflight
      ? "未找到成对的 mods 目录，跳过双端模组清单对照（仍可运行下方「升级前预警」核对旧世界与目标 mods）。"
      : "未找到成对的 mods 目录，跳过双端模组清单对照。"));
    if (data.hasPreflight) {
      const group=option("usePreflight","升级前预警 · 旧世界对照目标模组",!data.hasWorlds);
      group.append(node("p","适用于 1.20.1 旧世界和 Fabric 1.21.1 目标。默认只读，预警摘要隐藏具体物品名和坐标。"));
      const privateBox=option("preflightLocal","另生成本机处理清单，显示坐标和槽位",false);
      privateBox.append(node("p","含物品注册名和角色摘要，请勿公开。只在旧版副本中处理重要物品。"));
      const toggle=group.querySelector("input");
      privateBox.hidden=!toggle.checked;
      toggle.onchange=()=>{
        privateBox.hidden=!toggle.checked;
        if (!toggle.checked) $("preflightLocal").checked=false;
      };
      group.append(privateBox);
      body.append(group);
    }
    if (data.hasPreflight || data.hasWorlds) body.append(worldPicker("source","旧版世界"));
    if (data.hasWorlds) {
      const group = option("useWorlds","比较物品与库存",true);
      const worldBox = node("div");
      const pair = node("div",undefined,"pair");
      pair.append(worldPicker("target","目标世界"));
      const details = node("details");
      const marker = node("textarea"), label = node("label","已核实的占位注册名，每行一个");
      marker.id = label.htmlFor = "markers"; marker.rows = 2;
      marker.placeholder = "可留空。仅填写已确认的命名空间和注册名。";
      details.append(node("summary","指定占位标识（可选）"),label,marker);
      const privateBox = option("local","显示本机明细，包含名称和坐标",false);
      privateBox.append(node("p","要从旧档恢复背包、潜影盒或抽屉装备属性，请勾选此项。发现候选槽位后可先预览。"));
      privateBox.append(node("p","默认报告隐藏角色、名称原文和坐标。启用明细后请勿公开文件。"));
      worldBox.append(node("p","请核对这两个世界是否来自同一快照。即使种子相同，也可能是不同世界。"),
        pair,details,privateBox);
      group.append(worldBox);
      group.querySelector("input").onchange = e => {worldBox.hidden = !e.target.checked;};
      body.append(group);
    } else if (!data.hasPreflight) body.append(node("p","未找到成对的世界，本次只检查模组目录。"));
  }
  if (data.space) {
    const group = node("div",undefined,"group");
    group.append(node("h3",restoring ? "恢复一份新副本" : "备份整个旧版目录"),
      line("新建位置",data.workspace),
      numbers([["文件",data.files],["源大小",bytes(data.bytes)],["预计需用",bytes(data.space.estimatedBytes)],
               ["可用空间",bytes(data.space.freeBytes)]]),
      line("SHA-256",data.treeSha256));
    if (data.space.missingBytes) group.append(node("p","空间不足，还需 "+bytes(data.space.missingBytes)+"。请选择其他位置。","notice"));
    else group.append(node("p",restoring ? "恢复件仅包含备份时的进度。请先校验，再进入世界复查。"
      : "创建三份独立副本，使用旧版对照副本进行分析。目标目录只读。请保持游戏和同步程序关闭。","notice"));
    body.append(group);
  } else body.append(node("p","本次只读，不创建游戏副本。请保持游戏和服务器关闭。","notice"));
  $("start").textContent = restoring ? "确认恢复" : data.space ? "备份并体检" : "开始只读体检";
  $("start").dataset.locked = data.space?.missingBytes ? "yes" : "";
  show("review",1);
}
function links(files, name) {
  const bar = node("div",undefined,"links");
  for (const [type,title] of [["open","查看报告 ↗"],["html","保存 HTML"],["json","保存 JSON"]]) {
    const a = node("a",title,type==="open" ? "primary":"");
    const ext = type === "open" ? "html" : type;
    a.href = files[name+"."+ext];
    if (type==="open") {a.target = "_blank"; a.rel = "noopener";}
    else a.download = "MCBridge-"+name+"."+ext;
    bar.append(a);
  }
  return bar;
}
function lookupBox(result, files) {
  const section = node("section",undefined,"sheet lookup");
  section.id = "lookup";
  const n = result.mods.projects, report = result.online;
  section.append(node("div","MODRINTH　/　FABRIC 1.21.1","eyebrow"),
    node("h2",report ? "缺口查询结果" : "查找同项目发行文件"));
  if (!n) {
    section.append(node("p","没有可核对的项目编号。请重新选择目录，展开「匹配整合包清单」并提供对应的旧版 .mrpack。没有来源证据的文件不会联网查询。"));
    return section;
  }
  if (result.lookupError) section.append(node("p",result.lookupError,"notice"));
  if (report) {
    const t = report.totals;
    section.append(numbers([["正式版 · 不同文件",t.release||0],["正式版 · 文件相同",t.same||0],
      ["仅测试版",t.preview||0,true],["未查到匹配",t.empty||0],["来源未确认",t.unverified||0],
      ["查询未完成",report.incomplete,true]]));
    const stops = {cancelled:"已停止查询",rate_limit:"Modrinth 暂时限制了请求频率",
      timeout:"本轮查询超时",unavailable:"服务连续未能返回有效结果"};
    if (report.incomplete) section.append(node("p",(stops[report.stop]||"部分项目查询失败")+"。已保留其余结果，请稍后重试。","notice"));
    section.append(node("p","按旧文件计数。打开报告可查看版本和发布页。整合包可能主动移除了这些模组，尚未验证依赖与运行兼容性。"),
      links(files,"releases"));
  }
  if (!report || report.incomplete) {
    const info = node("div",undefined,report ? "group" : "");
    info.append(node("p",report ? "只重查上次未完成的项目。" :
      "本地缺口中有 "+n+" 个项目可查。仅核对已匹配旧版清单的项目，不按文件名猜测。"),
      node("p","点击后向 Modrinth 发送项目编号及目标版本条件。不会上传文件名、文件哈希或存档，也不会下载模组。"));
    const button = node("button",report ? "联网重试未完成项" : "联网查询 "+n+" 个项目","primary");
    button.onclick = () => submit("lookup",{report:files["mods.json"], consent:true});
    info.append(button);
    section.append(info);
  }
  return section;
}
function draftFolder(title, hint, preset, kind="folder") {
  const field=node("div",undefined,"field"), path=node("div",undefined,"path");
  const input=node("input"), button=node("button","浏览…");
  input.placeholder=hint;
  input.value=preset || "";
  input.setAttribute("aria-label",title);
  button.setAttribute("aria-label","浏览"+title);
  button.onclick=async()=>{
    picking=true;controls(true);
    try {
      const picked=await api("pick",{kind});
      if (picked.path) {input.value=picked.path;input.dispatchEvent(new Event("input"));}
    } catch(e) {warn(e.message);}
    finally {picking=false;controls(false);}
  };
  path.append(input,button);
  field.append(node("label",title),path);
  return {field,input};
}
function downloadBox(offers, report) {
  const panel=node("details");
  panel.append(node("summary","从 Modrinth 下载正式版候选 · "+offers.length+" 项可选"),
    node("p","仅勾选你信任且需要的文件。整合包作者可能有意移除某些模组。每次最多 128 项，共 1 GiB。每次下载都使用新目录。"));
  const all=option("chooseAll","全选",false).firstChild;
  const toggle=all.querySelector("input"), list=node("div",undefined,"offers");
  const choices=offers.map((item,i)=>{
    const label=option("offer"+i,item.file+" · "+bytes(item.size),false).firstChild;
    list.append(label);
    return label.querySelector("input");
  });
  const folder=draftFolder("候选存放目录","选择独立目录，程序会在里面新建子目录");
  const run=node("button",undefined,"primary");
  const selected=()=>offers.filter((item,i)=>choices[i].checked);
  const total=items=>items.reduce((n,item)=>n+item.size,0);
  function update() {
    const items=selected(), size=total(items);
    toggle.checked=items.length===offers.length;
    toggle.indeterminate=items.length>0 && !toggle.checked;
    run.textContent="下载并分析 "+items.length+" 项 · "+bytes(size);
    run.disabled=!items.length || items.length>128 || size>1073741824;
    run.dataset.locked=run.disabled?"yes":"";
  }
  toggle.onchange=()=>{for (const c of choices) c.checked=toggle.checked;update();};
  list.onchange=update;
  run.onclick=()=>{
    const items=selected(), output=folder.input.value.trim();
    if (!output) return folder.input.focus();
    if (confirm("从 cdn.modrinth.com 下载所选 "+items.length+" 个文件（"+bytes(total(items))+"）？\n服务会看到请求来源、项目和文件名。程序会核对长度和 SHA-512，再分析依赖。不会安装或运行模组。"))
      submit("collect",{report,output,projects:items.map(x=>x.project),confirm:true});
  };
  update();
  panel.append(all,list,folder.field,run);
  return panel;
}
function instanceBox(result, files) {
  const box=node("section",undefined,"sheet lookup");
  box.id="instance";
  const audit=result.audit, draft=result.draft;
  box.append(node("div","FABRIC 1.21.1　/　JAVA 21","eyebrow"),node("h2","依赖检查与隔离实例"));
  if (result.draftError) box.append(node("p",result.draftError,"notice"));
  if (result.collection) {
    const {received,rows,path}=result.collection;
    box.append(node("p","下载校验通过 "+received+" / "+rows.length+"。能否加入草稿请看依赖检查。下载记录见目录内 collection.json。"),
      line("候选目录",path));
    for (const row of rows) if (row.status!=="已校验")
      box.append(node("p",row.file+" · "+row.status,"notice"));
  }
  if (draft) {
    box.append(node("p","已校验 "+draft.count+" 个独立 JAR。请先查看依赖提示，草稿尚未启动验证。"),
      line("实例目录",draft.path),line("报告指纹",draft.digest));
  } else {
    box.append(node("p","按目标目录分析客户端依赖。生成时只复制目标顶层 JAR 和通过检查的候选，不复制配置、存档或账号。"));
    let incoming;
    if (result.online) {
      if (result.online.offers?.length) box.append(downloadBox(result.online.offers,files["releases.json"]));
      const choice=draftFolder("本地候选文件夹（可选）","留空时只检查目标目录",audit?.incoming);
      incoming=choice.input;
      box.append(choice.field,node("p","也可以手动指定仅含所需正式版 JAR 的目录。只接收与本次查询摘要相符且通过检查的文件。"));
    } else if (result.mods.projects) box.append(node("p","如需加入自选候选文件，请先完成上方联网查询。"));
    const run=node("button",audit?"重新分析":"分析依赖与候选文件",audit?"":"primary");
    run.onclick=()=>submit("audit",{report:files["mods.json"],incoming:incoming?.value.trim()||""});
    box.append(run);
    if (incoming && audit) incoming.oninput=()=>{
      const changed=incoming.value.trim()!==audit.incoming;
      if ($("buildDraft")) {
        $("buildDraft").disabled=changed;
        $("buildDraft").dataset.locked=changed?"yes":"";
      }
    };
  }
  if (!audit) return box;
  const t=audit.totals;
  box.append(numbers([["目标文件",t.target],["内嵌组件",t.nested],["未找到依赖",t.missing,true],
    ["声明冲突",t.conflicts,true],["依赖待核对",t.review,true],["候选可加入",t.accepted+" / "+t.candidates]]));
  for (const i of audit.alerts) box.append(node("p",i.mod+" · "+(i.kind==="breaks"?"声明冲突":"需要")+" "+i.name+" "+JSON.stringify(i.rule)+"，发现 "+(i.actual.join("、")||"无匹配项"),"notice"));
  if (t.notices) box.append(node("p","另有 "+t.notices+" 条文件或清单提示，详情见报告。"));
  box.append(links(files,"audit"));
  if (draft) {
    const solved=result.resolution;
    const block=node("div",undefined,"group");
    block.append(node("h3","Fabric 依赖解析"));
    if (solved) {
      const status = {resolved:"依赖解析通过",blocked:"依赖解析被阻止",partial:"有文件未参与解析"};
      block.append(node("p",status[solved.status]+" · 选中 "+solved.selected+" 个组件（含内置组件）。"));
      for (const item of solved.unused.slice(0,8)) {
        const aliases=solved.aliases[item.id];
        block.append(node("p",item.id+" "+item.version+" 未被选中。"+(aliases?"同名标识由 "+aliases.join("、")+" 提供。":""),"notice"));
      }
      for (const hint of solved.checks) block.append(node("p",hint));
      block.append(node("p","解析只验证组件选择，不证明功能等价或能进入游戏。"),links(files,"resolution"));
    } else if (audit.loader!=="0.16.10") {
      block.append(node("p","本版仅支持 Fabric Loader 0.16.10 的可选解析。其他版本请参考静态报告。"));
    } else {
      const jdk=draftFolder("可信的 JDK 21 安装目录","包含 bin 和 jmods 的目录");
      const loader=draftFolder("Fabric Loader 0.16.10","选择本机的 fabric-loader-0.16.10.jar","","loader");
      const solve=node("button","运行本机依赖解析","primary");
      solve.onclick=()=>{
        if (!jdk.input.value.trim()) return jdk.input.focus();
        if (!loader.input.value.trim()) return loader.input.focus();
        if(confirm("将运行所选 JDK 的 Java 和校验通过的 Fabric Loader。请确认 JDK 来自可信来源。"))
          submit("solve",{report:files["audit.json"],jdk:jdk.input.value.trim(),loader:loader.input.value.trim(),confirm:true});
      };
      block.append(node("p","可选。使用临时副本核对哪些组件会被选中。不会启动游戏或执行模组入口。请确保临时盘有足够空间。"),
        jdk.field,loader.field,solve);
    }
    box.append(block);
    return box;
  }
  if (!audit.canBuild) {
    box.append(node("p","暂不能生成。请提供对应的目标 .mrpack，确认目标文件完整且可以读取。","notice"));
    return box;
  }
  const output=draftFolder("独立存放目录","选择现有文件夹，程序会在里面新建子目录");
  const build=node("button","生成隔离实例草稿","primary");
  build.id="buildDraft";
  build.onclick=()=>{
    if (!output.input.value.trim()) {output.input.focus();return;}
    if (confirm("在所选位置新建独立目录并复制 "+(t.target+t.accepted)+" 个 JAR？\n未解决的依赖仍会保留。不会启动游戏。"))
      submit("assemble",{report:files["audit.json"],output:output.input.value.trim(),confirm:true});
  };
  box.append(node("p","Fabric Loader "+audit.loader+"　·　计划复制 "+(t.target+t.accepted)+" 个文件，约 "+bytes(audit.bytes)+"。未验证运行，原有冲突不会自动修复。","group"),output.field,build);
  return box;
}
function rescueBox(view, files) {
  const box=node("section",undefined,"sheet");
  box.id="slotRescue";
  const report=files["world.json"], copy=view.copy, preview=view.preview;
  const hosts={"minecraft:chest":"普通箱","minecraft:trapped_chest":"陷阱箱","minecraft:barrel":"木桶",
    "minecraft:dropper":"投掷器","minecraft:dispenser":"发射器","more_chests:iron_chest":"铁箱"};
  const colors={white:"白色",orange:"橙色",magenta:"品红色",light_blue:"淡蓝色",yellow:"黄色",lime:"黄绿色",
    pink:"粉红色",gray:"灰色",light_gray:"淡灰色",cyan:"青色",purple:"紫色",blue:"蓝色",brown:"棕色",
    green:"绿色",red:"红色",black:"黑色"};
  const enchants={efficiency:"效率",unbreaking:"耐久",fortune:"时运",silk_touch:"精准采集",
    sharpness:"锋利",protection:"保护",power:"力量",mending:"经验修补"};
  const label=row=>{
    const [x,y,z,slot]=row.slot;
    if (row.drawer || row.target==="drawer")
      return "四格抽屉 ("+[x,y,z].join(", ")+") · 格号 "+slot+" · "+row.id;
    const host=hosts[row.chest] || row.chest;
    const color=colors[row.id.slice(10).replace(/_shulker_box$/,"")];
    const item=row.id==="travelersbackpack:standard"?"旅行背包":
      row.id==="minecraft:shulker_box"?"潜影盒":color?color+"潜影盒":row.id;
    return host+" ("+[x,y,z].join(", ")+") · 外槽 "+slot+" · "+item;
  };
  box.append(node("div","实验功能　/　仅本机","eyebrow"));
  if (copy) {
    box.append(node("h2","独立副本已生成"),line("副本目录",copy.ready),line("副本指纹",copy.fingerprint));
    if (copy.error) box.append(node("p",copy.error,"notice"));
    else {
      const ok=copy.aligned===copy.count;
      box.append(node("h3","旧档与新副本 · 自动复查"),
        numbers([[copy.drawerCount?"所选槽位相符":"所选主仓相符",copy.aligned+" / "+copy.count,!ok],
                 ...(copy.drawerCount?[["抽屉装备相符",copy.drawerAligned+" / "+copy.drawerCount,
                    copy.drawerAligned!==copy.drawerCount]]:[]),
                 ["全部已查主仓相符",copy.inner.aligned],["主仓有差异",copy.inner.changed,true],
                 ["主仓未核实",copy.inner.unknown,true],["旧字段残留",copy.legacy,true]]));
      if (!ok) box.append(node("p","仍有所选槽位未核实或存在差异，请保留备份并查看复查报告。","notice"));
      box.append(node("p","抽屉装备属性与容器主仓分别统计。外层差异和其他未验证范围请查看复查报告。"),
        links(files,"rechecked"));
    }
    box.append(node("p","请用副本的另一份拷贝进入隔离实例，试取、放回、保存并重启核对。请勿覆盖原存档。","notice"));
    return box;
  }
  box.append(node("h2",preview?"核对将要恢复的物品":"从旧档恢复指定容器"),
    node("p","关闭游戏与同步程序。支持基础旅行背包、原版潜影盒及 Extended Drawers 四格抽屉的部分装备属性。已有目标数据或不支持的布局会阻止整批操作。"));
  if (view.choices.some(row=>row.drawer))
    box.append(node("p","抽屉格号从 0 开始。只补回原位装备属性，数量不变。请确认装备没有被更换、使用、修理或洗去附魔。","notice"));
  if (view.error) box.append(node("p",view.error,"notice lost"));
  const choose=()=>{
    const list=node("div",undefined,"offers");
    const inputs=view.choices.map((row,index)=>{
      const check=node("input"), field=node("label");
      check.type="checkbox";
      check.checked=!!preview?.indexes.includes(index);
      field.append(check,label(row)+(row.drawer?"　装备属性缺失":row.legacy?"　仅见旧字段":"　主仓未读出"));
      list.append(field);
      return check;
    });
    const folder=draftFolder("副本存放位置","选择两个输入目录之外的已有文件夹");
    const button=node("button","只读预览","primary"), status=node("span");
    const update=()=>{
      const count=inputs.filter(i=>i.checked).length;
      status.textContent="已选 "+count+" 个，最多 64 个。预览不写入文件。";
      button.disabled=!count || count>64 || !folder.input.value.trim();
      button.dataset.locked=button.disabled?"yes":"no";
    };
    list.onchange=folder.input.oninput=update;
    update();
    button.onclick=()=>submit("preview-rescue",{report,output:folder.input.value.trim(),
      indexes:inputs.flatMap((input,i)=>input.checked?[i]:[])});
    const actions=node("div",undefined,"actions");
    actions.append(status,button);
    box.append(list,folder.field,actions);
  };
  if (!preview) {choose();return box;}
  const body=node("div"), list=node("div",undefined,"rescueItems");
  const transfer=preview.transferCheck;
  if (transfer.scope==="readable_slots") {
    body.append(node("p","已检查 "+transfer.itemTypes+" 种待恢复物品，在其他可读槽位未发现同类物品增加。"));
    if (Object.keys(transfer.oldGaps).length || Object.keys(transfer.upgradedGaps).length)
      body.append(node("p","有未读出的库存或未覆盖区域，仍可能存在转存。请先查看存档差异报告，核对未验证范围。","notice"));
  }
  for (const row of preview.changes) {
    const card=node("article");
    card.append(node("b",label(row)));
    const drawer=row.target==="drawer";
    const contents=drawer ? [{item:{id:row.id,count:row.amount,components:row.components}}] : row.contents;
    for (const {slot,item} of contents) {
      const parts=[item.id+" × "+item.count], c=item.components;
      if (c) {
        if ("minecraft:custom_name" in c) {
          const name=JSON.parse(c["minecraft:custom_name"]);
          parts.push("名称 "+(typeof name==="string"?name:name.text));
        }
        parts.push("损伤 "+c["minecraft:damage"]);
        if ("minecraft:repair_cost" in c) parts.push("铁砧修复费用 "+c["minecraft:repair_cost"]);
        for (const [id,lvl] of Object.entries(c["minecraft:enchantments"].levels))
          parts.push((enchants[id.slice(10)] || id)+" "+lvl);
      }
      card.append(line(drawer?"恢复属性":"内槽 "+slot,parts.join(" · ")));
    }
    list.append(card);
  }
  const confirm=option("confirmRescue","我已核对两份存档来自同一世界，所选物品未取走、未转存，装备未替换或改动",false);
  const edit=node("button","重新选择槽位"), apply=node("button","生成副本并复查","primary");
  const actions=node("div",undefined,"actions");
  edit.onclick=()=>{body.remove();choose();};
  const check=confirm.querySelector("input");
  check.onchange=()=>{
    apply.disabled=!check.checked;
    apply.dataset.locked=apply.disabled?"yes":"no";
  };
  check.onchange();
  apply.onclick=()=>submit("apply-rescue",{report,ticket:preview.ticket,confirm:check.checked});
  actions.append(edit,apply);
  body.append(list,line("新建目录",preview.workspace),
    node("p","如果物品已被取走或转存，恢复可能造成重复。无法确认时，请停在预览。","notice"),
    confirm,actions);
  box.append(body);
  return box;
}

function done(result, files) {
  mode = result.mode;
  const area = $("results"), actions = node("div",undefined,"heading");
  const back = node("button","重新选择");
  back.onclick = () => setup(mode);
  actions.append(node("h2",result.errors.length ? "有项目未完成" : mode==="restore" ? "恢复件已校验" : "体检结果"),back);
  area.replaceChildren(actions);
  if (result.shutdown) {
    const r=result.shutdown, box=node("section",undefined,"sheet");
    box.append(node("div","单人游戏 · 关服日志","eyebrow"),node("h2",r.title),
      node("p",r.advice,r.state==="saved"?"":"notice"));
    if (r.note) box.append(node("p",r.note));
    const bar=node("div",undefined,"links"), link=node("a","保存脱敏摘要","primary");
    link.href=files["shutdown.json"];
    link.download="MCBridge-shutdown.json";
    bar.append(link);
    box.append(node("p","此检查只看保存与关服事件。物品是否保留，仍需用旧档和试跑后的副本对比。"),bar);
    area.append(box);
  }
  for (const error of result.errors) area.append(node("div",error,"notice"));
  if (result.receipt) {
    const r = result.receipt;
    const box = node("section",undefined,"sheet");
    const restored = mode === "restore";
    box.append(node("h2",restored ? "恢复到独立目录" : "旧版备份已校验"),line("工作目录",r.workspace));
    for (const [key,label] of [["snapshot","只读快照"],["baseline","旧版对照"],["trial","试验副本"],["instance","恢复件"]]) {
      if (r.copies[key]) box.append(line(label,r.copies[key]));
    }
    box.append(line("SHA-256",r.treeSha256),node("p",restored ? "使用原版本打开恢复件，存盘重启后复查关键物品。"
      : "另存工作目录和指纹，便于恢复。请勿直接启动只读快照。"));
    const bar = node("div",undefined,"links"), btn = node("button","复制路径和指纹");
    btn.onclick = async () => {
      try {await navigator.clipboard.writeText(r.workspace+"\n"+r.treeSha256);btn.textContent="已复制";}
      catch {btn.textContent="请手动复制上方路径和指纹";}
    };
    bar.append(btn);
    if (!restored) {
      const restore = node("button","使用这份快照恢复");
      restore.onclick = () => {$("archive").value=r.workspace;$("pin").value=r.treeSha256;setup("restore");};
      bar.append(restore);
    }
    box.append(bar);area.append(box);
  }
  if (result.preflight) {
    const w=result.preflight,t=w.totals,f=w.furnaces,lines=w.furnaceLines,box=node("section",undefined,"sheet");
    const message = t.absent ? "暂停升级。先核对缺少同名声明的命名空间和旧档中的物品。"
      : w.kilns?.observed ? "暂停升级，先核对窑炉和目标文件。"
      : f?.stacked ? "暂停升级，先检查电炉输入槽。"
      : lines?.upperLoaded || lines?.lowerLoaded || lines?.unverified ? "暂停升级，先检查电炉附近的漏斗。"
      : w.incomplete || t.alias+t.nested+t.review ? "有未核实的记录，请先查阅报告。" : "已读范围未见同名缺口，仍需在副本中验证。";
    box.append(node("h2","升级前预警"),node("p",message,"notice"),
      numbers([["未见同名 ID",t.absent,true],["待核对",t.alias+t.nested+t.review,true],["有同名声明",t.direct]]),
      node("p","按命名空间计数，不能推算物品损失。仅覆盖所选目录，更换目标文件后请重查。"));
    if (w.kilns?.observed) {
      const k = w.kilns;
      box.append(node("h3","Emi’s Kiln 窑炉"),
        numbers([["窑炉",k.observed],["输入槽有沙",k.loaded,true],["未核实",k.unverified,true]]),
        node("p",k.advice,"notice"));
    }
    if (f && Object.values(f).some(Boolean)) {
      box.append(node("h3","电炉升级前检查"),
        numbers([["输入槽堆叠",f.stacked,true],["单件输入",f.single],["仅其他槽有物品",f.other],
          ["三槽未见物品",f.empty],["未核实",f.unknown,true]]),
        node("p","先在旧版副本停止上料，核对出料、上下游库存和储能。槽位记录不能证明机器正在加工。"));
    }
    if (lines?.observed) {
      box.append(node("h3","电炉附近的漏斗"),
        numbers([["上漏斗有物品",lines.upperLoaded,true],["下漏斗有物品",lines.lowerLoaded,true],
          ["连接或物料未核实",lines.unverified,true]]),
        node("p","按电炉计数，各项可能重叠。请检查漏斗朝向、进出料设置和收集木桶。"));
    }
    if (w.inner.read || w.inner.unresolved) {
      box.append(node("h3","背包与潜影盒等内部存储"),
        numbers([["已读主仓",w.inner.read],["内层物品堆",w.inner.stacks],["未核实",w.inner.unresolved,true]]),
        node("p","最多读取三层。主仓有记录不代表升级后一定能取用。"));
    }
    if (w.incomplete) box.append(node("p","有未读全的文件或未覆盖内容，请查看报告。","notice"));
    box.append(node("h3","预警摘要 · 隐藏具体位置"),links(files,"preflight"));
    if (w.locationCount !== undefined) {
      box.append(node("h3","本机处理清单 · "+w.locationCount+" 组"),
        node("p","含具体位置、物品注册名和角色摘要，请勿公开。槽号以存档为准。","notice"),
        links(files,"preflight-local"));
    }
    area.append(box);
  }
  if (result.world) {
    const w=result.world, t=w.totals, box=node("section",undefined,"sheet");
    box.append(node("h2",result.rescue?.copy?"原始体检 · 恢复前":"存档物品差异"),node("p",w.mode==="local"?"本机明细含位置和名称，请勿公开。":"脱敏版，按原位置和槽位比较。"));
    const missing = w.missingSlots.total - w.missingSlots.possibleMoves;
    const energy = w.furnaceEnergy;
    const k = w.kilns;
    if (k && Object.values(k).some(Boolean))
      box.append(node("h3","Emi’s Kiln 窑炉"),
        numbers([["合计减少",k.fewer,true],["持平",k.same],["增加",k.more],["未核实",k.unverified,true]]),
        node("p","按台统计炉内沙和玻璃合计的变化。煤单列。请与首次升级前的备份核对，持平不能证明恢复。"));
    const lines = w.furnaceLines;
    if (lines?.observed)
      box.append(node("h3","电炉产线核对"),
        numbers([["折算减少",lines.decreased,true],["折算增加",lines.increased],["折算相同",lines.same],
          ["未核实",lines.unverified,true]]),
        node("p","按产线计数。仅对匹配布局按一比一试算，请打开报告核对五处读数。差值不能证明损失。"));
    if (energy && (energy.changed || energy.same || energy.unverified))
      box.append(node("p","电炉储能 · "+energy.changed+" 台变化，"+energy.same+" 台相同，"+energy.unverified+
        " 台未核实。请打开存档报告核对库存和供电情况，正常加工也会耗电。","notice"));
    if (w.stockedAtAir || missing || w.innerRisk.unread || w.innerRisk.empty) {
      const warnings = ["暂停升级，保留原档。"];
      if (w.stockedAtAir) warnings.push(w.stockedAtAir+" 处原有物品的容器位置已读到空气。");
      if (missing) warnings.push("原槽未见物品，"+missing+" 个槽位需追查。");
      if (w.innerRisk.unread) warnings.push(w.innerRisk.unread+" 个槽位外层仍在，来源主仓有物品，目标主仓未读出。");
      if (w.innerRisk.empty) warnings.push(w.innerRisk.empty+" 个槽位外层仍在，来源主仓有物品，目标主仓为空。");
      warnings.push("这些风险可能计入未核实。请打开报告检查原位置和物品去向。");
      box.append(node("p",warnings.join("\n"),"notice lost"));
    }
    box.append(numbers([["直接差异",t.changed,true],["占位",t.placeholder,true],["未核实",t.unverified,true],
                        ["目标新增",t.added],["已查字段相符",t.aligned]]));
      if (w.legacyConflicts) box.append(node("p","暂停升级。目标有 "+w.legacyConflicts+" 个外槽保留旧背包库存字段，请先复核，不要直接写回。","notice"));
      if (w.conflictingSlots) box.append(node("p","同格不同 · "+w.conflictingSlots+" 个内槽的新旧记录在物品标识或数量上不同。请查看目标背包的两份记录，不能相加。","notice"));
      if (w.possibleMoveCount) box.append(node("p","可能移位 · "+w.possibleMoveCount+" 堆物品。打开存档报告查看原槽和目标槽。仍需在副本中核实，原差异已保留。"));
      const balance = w.quantityBalance;
      const loot = w.lootTables;
      if (loot.stockedToTable) box.append(node("p","暂停升级。"+loot.stockedToTable+" 处原有物品的容器，在目标中只见战利品表。请保留原件，核对物品去向。","notice"));
      if (balance.state === "observed") {
        const q = balance.summary;
        box.append(node("h3","可比库存总量 · 按物品种类计"),
          numbers([["数量减少",q.decreased,true],["数量增加",q.increased],["等量属性变化",q.attributes,true],
                   ["等量分堆变化",q.repacked],["总量与分布相同",q.steady]]),
          node("p","共跳过 "+balance.excludedGroups+" 组库存和 "+balance.excludedSlots+" 处槽位。仅统计可比范围，减少不代表永久丢失。打开报告核对具体数量。"));
      } else box.append(node("p",balance.state === "unknown_seed" ? "无法核对世界种子，未计算物品总量。" : "没有可比物品记录，无法判断总量变化。"));
      if (loot.groups) {
        const c = loot.counts;
        box.append(node("h3","战利品表容器（未开箱生成规则 · "+loot.groups+" 组，共跳过 "+balance.excludedGroups+" 组）"),
          numbers([["表名和种子相同",c.same || 0],["表名或种子变化",c.changed || 0,true],
                   ["仅来源观察到",c.source_only || 0],["仅目标观察到",c.target_only || 0],
                   ["其他情况",loot.groups-(c.same||0)-(c.changed||0)-(c.source_only||0)-(c.target_only||0)]]),
          node("p","与上方实际库存风险分开展示，未计入物品总量；战利品表不能证明箱子为空或物品已保留。只有原有物品仅剩战利品表时才在顶部置顶暂停。"));
      }
      if (w.inner.changed || w.inner.aligned || w.inner.unknown) {
        box.append(node("h3","内层主仓 · 按外层槽位计"),
          numbers([["有差异",w.inner.changed,true],["未核实",w.inner.unknown,true],["已查字段相符",w.inner.aligned]]),
          node("p","请打开报告核对残留旧字段和内槽变化。外层的未核实状态单独保留。"));
      }
      if (w.gaps.some(x=>Object.keys(x).length)) box.append(node("p","有未覆盖范围，请查看报告底部的读取明细。","notice"));
    box.append(node("p","计数单位为槽位或整组记录。相符项不能证明整个存档安全。"),links(files,"world"));
    if (!result.rescue && w.mode!=="local" && w.quantityBalance.summary?.attributes)
      box.append(node("p","若 Extended Drawers 装备数量没变但属性消失，可勾选「显示本机明细」重新体检，检查候选格。"));
    if (!result.rescue && (w.innerRisk.unread || w.legacyConflicts))
      box.append(node("p",w.mode==="local"?"当前未找到符合恢复范围的外槽。请在独立副本人工检查。":"如需尝试恢复指定槽位，请重新体检并勾选「显示本机明细」。"));
    area.append(box);
    if (result.rescue) area.append(rescueBox(result.rescue,files));
  }
  if (result.mods) {
    const m=result.mods, t=m.totals, box=node("section",undefined,"sheet");
    box.append(node("h2","模组文件清单"),node("p","旧版 "+m.files[0]+" 个文件 · 目标 "+m.files[1]+" 个文件"),
      numbers([["本地缺口",t.gap,true],["待复核",t.candidate,true],["无法判断",t.unknown,true],["原生匹配",t.native]]));
    if (m.notes.length) box.append(node("p",m.notes.join("。")+"。","notice"));
    box.append(node("p","本地报告含文件名，缺口仅针对目标目录。联网查询不会改写本地结论。"),links(files,"mods"));
    area.append(box);
    if (t.gap) area.append(lookupBox(result, files));
    area.append(instanceBox(result, files));
  }
  if (Object.keys(files).length) area.append(node("p","报告只暂存在本机内存中。如需保留，请在下一次检查或退出前保存。"));
  show("results",2);
  if (result.rescue && (result.rescue.preview || result.rescue.copy || result.rescue.error))
    $("slotRescue").scrollIntoView({block:"start"});
  else if (result.audit || result.draftError) $("instance")?.scrollIntoView({block:"nearest"});
  else if (result.online || result.lookupError) $("lookup")?.scrollIntoView({block:"nearest"});
}

async function refresh(initial = false) {
  if (pending || closed) return;
  pending = true;
  try {
    const state = await api("state");
    connected(true);
    if (initial || busy || state.phase === "busy") {
      busy = state.phase === "busy";
      if (busy) {
        if (phase !== "busy") {
          since = Date.now();
          show("busy", state.lookup || phase==="review" || phase==="results" ? 2 : 1);
        }
        $("cancelQuery").hidden = !state.lookup;
        $("cancelQuery").disabled = !state.lookup;
        $("stage").textContent = state.message;
        $("seconds").textContent = "已用 "+Math.floor((Date.now()-since)/1000)+" 秒";
      } else if (state.phase === "review") review(state.plan);
      else if (state.phase === "done") done(state.result,state.links);
      else if (state.phase === "error") {
        pending = false;
        setup(mode);
        warn(state.message + (state.workspace ? "\n工作目录 " + state.workspace + "。可能留有中断件，请勿直接启动。" : ""));
      } else controls(false);
    } else if (!closed && !picking) controls(false);
  } catch (e) {
    connected(false);
    warn("本机工具连接中断。请重新打开程序，已有的备份不会被删除。");
    controls(true);
  } finally {pending = false;}
}
async function submit(action, data) {
  if (busy || closed) return;
  warn();controls(true);
  try {
    await api(action,data);
    busy = true;
    await refresh();
  } catch(e) {controls(false);warn(e.message);}
}
$("cancelQuery").onclick = async () => {
  try {await api("cancel");} catch {await refresh();}
};
$("setup").onsubmit = e => {
  e.preventDefault();
  const data = {mode,output:$("output").value};
  if (mode==="restore") Object.assign(data,{source:$("archive").value,pin:$("pin").value.trim()});
  else {
    for(const id of ["source","target","sourcePack","targetPack"]) data[id]=$(id).value.trim();
    data.backup = $("backup").checked;
  }
  submit("prepare",data);
};
$("review").onsubmit = e => {
  e.preventDefault();
  const data = {ticket:plan.ticket,worlds:!!$("useWorlds")?.checked,mods:!!$("useMods")?.checked};
  if ($("usePreflight")?.checked) Object.assign(data,{preflight:true,source:$("sourceWorld").value,
    preflightLocal:$("preflightLocal").checked});
  if(data.worlds) Object.assign(data,{source:$("sourceWorld").value,target:$("targetWorld").value,
    local:$("local").checked,markers:$("markers").value.split(/\s+/).filter(Boolean)});
  submit("run",data);
};
for (const button of document.querySelectorAll("[data-pick]")) {
  button.onclick = async () => {
    const id=button.dataset.pick;
    picking=true;controls(true);warn();
    try {
      const response=await api("pick",{kind:id==="gameLog"?"log":id.endsWith("Pack")?"pack":"folder"});
      if(response.path) $(id).value=response.path;
    } catch(e) {warn(e.message);}
    finally {picking=false;controls(false);}
  };
}
$("inspectLog").onclick=()=>{
  const path=$("gameLog").value.trim();
  if (!path) {warn("请先选择游戏日志。");return;}
  submit("shutdown",{path});
};
$("gameLog").onkeydown=e=>{
  if(e.key==="Enter"){e.preventDefault();$("inspectLog").click();}
};
$("check").onclick=()=>setup("check");
$("restore").onclick=()=>setup("restore");
$("backup").onchange=updateOutput;
document.querySelector(".back").onclick=()=>setup(mode);
$("exit").onclick=async()=>{
  if(phase==="results" && !confirm("未保存的报告会随工具退出而关闭，确认退出？")) return;
  try {
    await api("exit");
    closed=true; controls(true);
    sessionStorage.removeItem(key);
    connected(false);
    document.querySelector("main").replaceChildren(node("h2","工具已退出，可以关闭本页。","sheet"));
  } catch(e) {warn(e.message);}
};
function drawScene(){
  const c=$("scene").getContext("2d");
  c.scale(2,2);
  function face(color,...points){
    c.fillStyle=color; c.beginPath();
    for (const point of points) c.lineTo(...point);
    c.closePath(); c.fill();
  }
  function block(x,y,w,h,colors){
    const [top,left,right]=colors, a=w/2;
    face(left,[x-w,y],[x,y+a],[x,y+a+h],[x-w,y+h]);
    face(right,[x,y+a],[x+w,y],[x+w,y+h],[x,y+a+h]);
    face(top,[x,y-a],[x+w,y],[x,y+a],[x-w,y]);
  }
  const stone=["#abcfc5","#78ae9e","#427e73"],dark=["#789f99","#579182","#2c6b66"];
  const wood=["#ffc680","#cb8551","#995731"],pine=["#40ad85","#198663","#075952"];
  function island(x,y,scale){
    c.save(); c.translate(x,y);c.scale(scale,scale);
    for(let row=0;row<5;row++)for(let i=0;i<5;i++){
      const px=(i-row)*13,py=(i+row)*6.5-26;
      block(px,py,13.3,16+(i*5+row*7)%13,(row+i)%3?stone:dark);
      block(px,py-5,13.3,6,[(row+i)%3?"#9ddc96":"#bde6aa","#5eb089","#338769"]);
    }
    block(-17,-25,6,18,wood);block(-17,-43,19,17,pine);block(-17,-55,13,13,pine);
    block(12,-17,10,6,pine);block(-36,-8,7,5,pine);
    c.restore();
  }
  for(let x=10;x<360;x+=12)for(let y=10;y<150;y+=12){
    c.fillStyle="#cce1d8";c.fillRect(x,y,1.3,1.3);
  }
  island(80,101,.94);island(282,77,1);
  for(let i=0;i<11;i++){
    const x=118+i*12.5,y=94-i*1.4-12*Math.sin(i*.314);
    block(x,y,13,6,i%3?wood:["#ffdb9a","#df995b","#a66336"]);
    if(i%2===0){block(x-6,y-10,3,7,dark);block(x+6,y-6,3,7,dark);}
  }
  block(308,32,2.5,36,dark);
  face("#ed8c4d",[309,31],[333,20],[333,32],[309,44]);
  block(179,40,6,6,stone);block(201,125,8,8,pine);block(349,96,5,6,stone);
}
drawScene();
setup("check");
controls(true);
refresh(true);
setInterval(()=>{if(busy)refresh();},650);
setInterval(()=>{if(!busy)refresh();},25000);
