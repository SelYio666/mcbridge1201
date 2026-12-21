"""Local checkup with separate opt-ins for lookup and staging. Never runs mods."""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import queue
import secrets
import sys
import threading
import time
import webbrowser

sys.dont_write_bytecode = True

from migration import collect, desktop, desk_rescue, difference, files, instance, releases, solver
from migration.files import Refused
from migration import shutdown

WEB = Path(__file__).resolve().parent / "desk_web"
STATIC = {"/": ("index.html", "text/html"), "/desk.js": ("desk.js", "text/javascript"),
          "/desk.css": ("desk.css", "text/css")}


class Desk:
    def __init__(self):
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.dialogs = queue.Queue()
        self.picking = False
        self.last_seen = time.monotonic()
        self.plan = None
        self.inputs = None
        self.incoming = None
        self.documents = {}
        self.rescue = None
        self.cancel_lookup = None
        self.state = {"phase": "idle"}

    def progress(self, message):
        with self.lock:
            self.state = {"phase": "busy", "message": message, "lookup": self.cancel_lookup is not None}

    def handle(self, action, data):
        with self.lock:
            self.last_seen = time.monotonic()
            if action == "state":
                return self.state
            if action == "cancel" and self.cancel_lookup is not None:
                self.cancel_lookup.set()
                return {}
            if self.stop.is_set() or self.picking or self.state["phase"] == "busy":
                raise Refused("任务正在运行，请等待完成")
            if action in ("preview-rescue", "apply-rescue"):
                last = self.state
                if (not self.rescue or last["phase"] != "done"
                        or data.get("report") != last["links"]["world.json"]):
                    raise Refused("请在当前本机明细报告中选择恢复范围")
                if action == "preview-rescue":
                    request = self.rescue.start(data)
                    self.progress("正在只读核对槽位与两份存档的指纹")
                else:
                    request = self.rescue.consume(data)
                    self.progress("重新核对计划，在独立目录生成副本")
                threading.Thread(target=self.rescue_job, args=(action, data, request, last),
                                 daemon=False).start()
                return {"phase": "busy"}
            if action in ("audit", "assemble", "solve", "collect"):
                last = self.state
                name = {"collect": "releases.json", "audit": "mods.json"}.get(action, "audit.json")
                path = last.get("links", {}).get(name)
                if (not path or last["phase"] != "done" or not self.inputs
                        or (action == "solve" and ("draft" not in last["result"] or data.get("confirm") is not True))
                        or data.get("report") != path or (action in ("collect", "assemble") and
                            (data.get("confirm") is not True or "draft" in last["result"]))):
                    raise Refused("请重新确认当前报告和生成范围")
                if action == "collect":
                    chosen = collect.select(json.loads(self.documents[path]), data.get("projects"))
                    data = dict(output=data.get("output"), chosen=chosen)
                    self.cancel_lookup = threading.Event()
                self.progress("准备分析依赖" if action == "audit" else "检查隔离位置")
                threading.Thread(target=self.draft, args=(action, data, last), daemon=False).start()
                return {"phase": "busy"}
            if action == "lookup":
                last = self.state
                report = last.get("links", {}).get("mods.json")
                if (last["phase"] != "done" or not report or data.get("report") != report
                        or data.get("consent") is not True or not last["result"]["mods"]["projects"]
                        or last["result"].get("online", {}).get("incomplete") == 0):
                    raise Refused("请在本次模组报告中确认查询范围")
                self.cancel_lookup = threading.Event()
                self.progress("准备查询 Modrinth")
                threading.Thread(target=self.lookup, args=(last,), daemon=False).start()
                return {"phase": "busy"}
            if action == "exit":
                self.stop.set()
                return {}
            if action == "pick":
                self.picking = True
                response = queue.Queue()
                self.dialogs.put((data.get("kind"), response))
            elif action in ("prepare", "run", "shutdown"):
                if action == "run":
                    if not self.plan or data.get("ticket") != self.plan["ticket"]:
                        raise Refused("目录信息已失效，请重新检查")
                    desktop.validate(self.plan, data)
                plan, self.plan = self.plan, None
                self.inputs = self.incoming = None
                self.rescue = None
                self.documents = {}
                self.progress("正在准备")
                threading.Thread(target=self.work, args=(action, data, plan), daemon=False).start()
                return {"phase": "busy"}
            else:
                raise Refused("未知操作")
        try:
            selected = response.get()
            if selected is None:
                raise Refused("无法打开 Windows 选择框，请粘贴完整路径")
            return {"path": selected}
        finally:
            with self.lock:
                self.picking = False
                self.last_seen = time.monotonic()

    def rescue_job(self, action, data, request, last):
        links = dict(last["links"])
        result = dict(last["result"])
        view = {"choices": result["rescue"]["choices"]}
        result["rescue"] = view
        additions = {}
        try:
            if action == "preview-rescue":
                view["preview"] = self.rescue.plan(request, data.get("output"))
            else:
                view["copy"], docs = self.rescue.apply(request, self.progress)
                for name, content in docs.items():
                    links[name] = "/report/" + secrets.token_urlsafe(20) + "/" + name
                    additions[links[name]] = content
        except Exception as exc:
            view["error"] = desktop.explain(exc)
            if action == "apply-rescue":
                view["error"] += " 请重新预览。若留有未完成目录，请勿使用。" + request["workspace"]
        with self.lock:
            if "copy" in view:
                self.rescue = None
            self.documents.update(additions)
            self.last_seen = time.monotonic()
            self.state = {"phase": "done", "result": result, "links": links}

    def draft(self, action, data, last):
        links = dict(last["links"])
        result = dict(last["result"])
        docs = dict(self.documents)
        job = None
        try:
            plan = self.inputs
            roots = [Path(plan[side]["path"]) for side in ("source", "target")]
            if "workspace" in plan:
                roots.append(Path(plan["workspace"]))
            target = files.directory(roots[1] / plan["target"]["mods"])
            if action == "solve":
                jdk = desktop.folder(data.get("jdk"))
                path = desktop.absolute(data.get("loader"))
                loader = files.directory(path.parent) / path.name
                report = solver.verify(result["draft"], json.loads(docs[links["audit.json"]]),
                                       jdk, loader, self.progress)
                for ext, content in (("html", solver.render(report)), ("json", desktop.as_json(report))):
                    name = "resolution." + ext
                    docs.pop(links.get(name), None)
                    links[name] = "/report/" + secrets.token_urlsafe(20) + "/" + name
                    docs[links[name]] = content
                result["resolution"] = {**{k: report[k] for k in ("status", "unused", "aliases", "checks")},
                                        "selected": len(report["selected"])}
            elif action in ("audit", "collect"):
                result.pop("collection", None)
                incoming = desktop.folder(data["incoming"]) if data.get("incoming") else None
                online = json.loads(docs[links["releases.json"]]) if "releases.json" in links else None
                if action == "collect":
                    job = desktop.workspace(data.get("output"), roots, "Candidates")
                    result["collection"] = collect.run(job, data["chosen"], self.progress, self.cancel_lookup)
                    incoming = job
                    with self.lock:
                        self.cancel_lookup = None
                if incoming:
                    if not online:
                        raise Refused("请先完成缺口查询，再选择本地候选文件夹")
                    for root in roots:
                        files.disjoint(root, incoming)
                report = instance.analyze(target, json.loads(docs[links["mods.json"]]),
                                          incoming, online, self.progress)
                if action == "collect":
                    expected = {r["file"]: r["sha512"] for r in result["collection"]["rows"]
                                if r["status"] == "已校验"}
                    if {r["file"]: r["sha512"] for r in report["checked"]} != expected:
                        raise Refused("下载后候选目录已变化，请重新检查")
                for ext, content in (("html", instance.render(report)), ("json", desktop.as_json(report))):
                    name = "audit." + ext
                    docs.pop(links.get(name), None)
                    links[name] = "/report/" + secrets.token_urlsafe(20) + "/" + name
                    docs[links[name]] = content
                brief = {k: report[k] for k in ("totals", "bytes", "canBuild", "loader")}
                brief["incoming"] = str(incoming) if incoming else ""
                brief["alerts"] = [i for i in report["issues"] if i["status"] in
                                   ("missing", "breaks", "conflict")][:4]
                result["audit"] = brief
                result.pop("draft", None)
                result.pop("resolution", None)
                for ext in ("html", "json"):
                    docs.pop(links.pop("resolution."+ext, None), None)
                self.incoming = incoming
            else:
                report = json.loads(docs[links["audit.json"]])
                if self.incoming:
                    roots.append(self.incoming)
                job = desktop.workspace(data.get("output"), roots, "Fabric-1211")
                result["draft"] = instance.assemble(report, target, self.incoming, job, roots, self.progress)
            result.pop("draftError", None)
        except Exception as exc:
            links, docs = dict(last["links"]), dict(self.documents)
            if action in ("solve", "audit", "collect"):
                result.pop("resolution", None)
                for ext in ("html", "json"):
                    docs.pop(links.pop("resolution."+ext, None), None)
            if action in ("audit", "collect"):
                for key in ("audit.json", "audit.html"):
                    docs.pop(links.pop(key, None), None)
                result.pop("audit", None)
                result.pop("draft", None)
                self.incoming = None
            result["draftError"] = desktop.explain(exc)
            if job:
                result["draftError"] += f" 未完成目录 {job}。请勿启动中间文件。"
        with self.lock:
            self.cancel_lookup = None
            self.documents = docs
            self.last_seen = time.monotonic()
            self.state = {"phase": "done", "result": result, "links": links}

    def lookup(self, last):
        # Keep original documents and restore the results screen even on network errors.
        links = dict(last["links"])
        result = dict(last["result"])
        additions = {}
        try:
            rows = releases.gaps(json.loads(self.documents[links["mods.json"]]))
            prior = json.loads(self.documents[links["releases.json"]]) if "releases.json" in links else None
            report = releases.query(rows, self.progress, self.cancel_lookup, prior)
            documents = {"releases.json": desktop.as_json(report), "releases.html": releases.render(report)}
            for name, value in documents.items():
                links[name] = "/report/" + secrets.token_urlsafe(20) + "/" + name
                additions[links[name]] = value
            result["online"] = {key: report[key] for key in ("updated", "totals", "incomplete", "stop")}
            result["online"]["offers"] = [dict(project=p, file=v["file"], size=v["size"])
                                           for p, v in collect.offers(report).items()]
            for key in ("audit", "draft", "draftError", "resolution", "collection"):
                result.pop(key, None)
            for key in ("audit.json", "audit.html", "resolution.json", "resolution.html"):
                links.pop(key, None)
            self.incoming = None
            result.pop("lookupError", None)
        except Exception:
            links, additions = last["links"], {}
            result["lookupError"] = "查询中断，本地报告仍可查看。请稍后重试。"
        with self.lock:
            self.documents = {key: val for key, val in self.documents.items() if key in links.values()}
            self.documents.update(additions)
            self.cancel_lookup = None
            self.last_seen = time.monotonic()
            self.state = {"phase": "done", "result": result, "links": links}

    def work(self, action, data, plan):
        try:
            if action == "prepare":
                prepared = desktop.prepare(data, self.progress)
                prepared["ticket"] = secrets.token_urlsafe(18)
                with self.lock:
                    self.plan = prepared
                    self.state = {"phase": "review", "plan": prepared}
            else:
                if action == "shutdown":
                    self.progress("正在本机核对进世界、关服和保存记录")
                    report = shutdown.summary(desktop.absolute(data.get("path")))
                    result = {"mode": "check", "errors": [], "shutdown": report}
                    documents = {"shutdown.json": desktop.as_json(report)}
                else:
                    result, documents = desktop.run(plan, data, self.progress)
                session = None
                if "world.json" in documents and result["world"]["mode"] == "local":
                    session = desk_rescue.Session(plan, data, result, json.loads(documents["world.json"]))
                    if session.choices:
                        result["rescue"] = {"choices": session.choices}
                    else:
                        session = None
                if "mods.json" in documents:
                    rows = releases.gaps(json.loads(documents["mods.json"]))
                    result["mods"]["projects"] = len({r["project"] for r in rows if r["project"]})
                names = {name: "/report/" + secrets.token_urlsafe(20) + "/" + name for name in documents}
                with self.lock:
                    self.documents = {names[key]: value for key, value in documents.items()}
                    self.inputs = plan if "mods.json" in documents else None
                    self.rescue = session
                    self.state = {"phase": "done", "result": result, "links": names}
        except Exception as exc:
            with self.lock:
                self.state = {"phase": "error", "message": desktop.explain(exc)}
                if action == "run" and "workspace" in plan:
                    self.state["workspace"] = plan["workspace"]
        finally:
            self.last_seen = time.monotonic()


def pick(kind):
    import tkinter as tk
    from tkinter import filedialog
    window = tk.Tk()
    try:
        window.withdraw()
        window.attributes("-topmost", True)
        window.update()
        if kind == "log":
            return filedialog.askopenfilename(parent=window, title="选择单次游戏日志",
                                              filetypes=[("游戏日志", "*.log *.txt")])
        if kind == "loader":
            return filedialog.askopenfilename(parent=window, title="选择 Fabric Loader 0.16.10",
                                              filetypes=[("Fabric Loader", "*.jar")])
        if kind == "pack":
            return filedialog.askopenfilename(parent=window, title="选择整合包索引",
                                              filetypes=[("Modrinth 整合包", "*.mrpack")])
        return filedialog.askdirectory(parent=window, title="选择本机目录", mustexist=True)
    finally:
        window.destroy()


class Handler(BaseHTTPRequestHandler):
    server_version = "MCBridge"

    def log_message(self, *args):
        pass  # Keep paths and report capabilities out of terminal logs.

    def send(self, code, data, kind="application/json", *, report=False):
        if not isinstance(data, bytes):
            data = data.encode("utf-8", "backslashreplace")
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        policy = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
        if report:
            policy += "style-src 'unsafe-inline'; script-src 'unsafe-inline'"
        else:
            policy += "script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:"
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.headers.get("Host") != self.server.authority:
            return self.send(403, "{}")
        if self.path in STATIC:
            file, mime = STATIC[self.path]
            return self.send(200, (WEB / file).read_bytes(), mime)
        if self.path == "/example":
            return self.send(200, difference.html(json.loads((WEB / "example.json").read_bytes())),
                             "text/html", report=True)
        with self.server.desk.lock:
            doc = self.server.desk.documents.get(self.path)
        if doc is None:
            return self.send(404, "{}")
        kind = "text/html" if self.path.endswith(".html") else "application/json"
        self.send(200, doc, kind, report=True)

    def do_POST(self):
        desk = self.server.desk
        token = self.headers.get("X-MCBridge", "")
        if (self.headers.get("Host") != self.server.authority
                or self.headers.get("Origin") != "http://" + self.server.authority
                or not token.isascii() or not secrets.compare_digest(token, desk.token)
                or self.headers.get_content_type() != "application/json"
                or not self.path.startswith("/api/")):
            return self.send(403, '{"error":"连接已失效，请重新打开程序。"}')
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= size <= 65536:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError
            value = desk.handle(self.path[5:], data)
            return self.send(200, desktop.as_json(value))
        except (ValueError, RecursionError) as exc:
            return self.send(400, desktop.as_json({"error": str(exc) if isinstance(exc, Refused)
                                                   else "输入格式有误，请重新检查"}))


def server():
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.authority = "127.0.0.1:" + str(http.server_port)
    http.desk = Desk()
    return http


def main():
    parser = argparse.ArgumentParser(description="MCBridge 迁移体检")
    parser.add_argument("--no-browser", action="store_true", help="在终端打印本地入口，不自动打开")
    args = parser.parse_args()
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.SetProcessDPIAware()
    with server() as http:
        desk = http.desk
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        url = "http://" + http.authority + "/#" + desk.token
        try:
            if args.no_browser:
                print(url, flush=True)
            elif not webbrowser.open(url):
                if os.name == "nt":
                    ctypes.windll.user32.MessageBoxW(0, "请在本机浏览器打开以下地址\n" + url, "MCBridge", 0)
                else:
                    print(url, flush=True)
            while not desk.stop.is_set():
                try:
                    is_pack, response = desk.dialogs.get(timeout=0.35)
                except queue.Empty:
                    with desk.lock:
                        if (not desk.picking and desk.state["phase"] != "busy"
                                and time.monotonic() - desk.last_seen > 180):
                            desk.stop.set()
                    continue
                try:
                    selected = pick(is_pack)
                except Exception:
                    selected = None
                response.put(selected)
        finally:
            http.shutdown()


if __name__ == "__main__":
    main()
