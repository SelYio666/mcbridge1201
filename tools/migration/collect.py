"""Explicitly selected Modrinth primary releases, staged outside both instances."""
from collections import Counter
import hashlib
from http.client import HTTPSConnection, HTTPException
from pathlib import PureWindowsPath
import re
import shutil
import time
from urllib.parse import unquote

from . import files, releases
from .files import Refused

HOST = "cdn.modrinth.com"
BASE = "https://" + HOST


class Incomplete(Exception):
    """Abort the atomic write before the staging file gains a .jar suffix."""


def eligible(row):
    item = row.get("candidate") or {}
    project, version = row.get("project"), item.get("id")
    if (row.get("status") not in ("release", "same") or item.get("type") != "release"
            or not releases.ID.fullmatch(project or "") or not releases.ID.fullmatch(version or "")
            or not re.fullmatch("[a-f0-9]{128}", item.get("sha512", ""))
            or type(item.get("size")) is not int or not 0 < item["size"] <= 256 << 20):
        return False
    name = item["file"]
    prefix = f"{BASE}/data/{project}/versions/"
    url = item.get("download", "")
    segment, _, tail = url[len(prefix):].partition("/")
    # Some older releases use the published version number in place of the ID.
    if segment != version and not (
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9._+-]|%2[bB]){0,100}", segment)
            and unquote(segment) == item.get("version")):
        return False
    return (url.startswith(prefix) and bool(re.fullmatch(r"(?:[a-zA-Z0-9._~!$&'()+,;=@\[\]-]|%[a-fA-F0-9]{2})+", tail))
            and unquote(tail) == name and name.lower().endswith(".jar")
            and 4 < len(name) <= 180 and not name.startswith((".", " "))
            and not re.search(r'[\x00-\x1f\x7f<>:"/\\|?*%\ufffd]', name)
            and not PureWindowsPath(name).is_reserved())


def offers(report):
    rows = report["rows"]
    hashes = Counter(r["candidate"]["sha512"] for r in rows if "candidate" in r)
    projects = Counter(r["project"] for r in rows)
    return {r["project"]: r["candidate"] for r in rows if eligible(r)
            and projects[r["project"]] == 1 and hashes[r["candidate"]["sha512"]] == 1}


def select(report, projects):
    allowed = offers(report)
    if (not isinstance(projects, list) or not 1 <= len(projects) <= 128
            or any(not isinstance(p, str) or p not in allowed for p in projects)
            or len(set(projects)) != len(projects)):
        raise Refused("请在本次查询中选择 1 至 128 个可下载的正式版项目")
    chosen = {p: allowed[p] for p in projects}
    if len({v["file"].casefold() for v in chosen.values()}) != len(chosen):
        raise Refused("候选文件同名，请分开选择")
    if sum(v["size"] for v in chosen.values()) > 1 << 30:
        raise Refused("每次合计最多下载 1 GiB，请减少选择")
    return chosen


def transfer(job, item, cancel, deadline):
    conn = HTTPSConnection(HOST, timeout=12)
    try:
        conn.request("GET", item["download"][len(BASE):], headers={
            "User-Agent": "SelYio666/mcbridge1201/0.3 (https://github.com/SelYio666/mcbridge1201)"})
        response = conn.getresponse()
        if response.status != 200:
            return "限流" if response.status == 429 else "HTTP " + str(response.status)
        left = item["size"]
        if response.getheader("Content-Length") not in (None, str(left)):
            return "长度不符"
        digest = hashlib.sha512()
        with files.new_file(job, job / item["file"]) as out:
            while True:
                if cancel.is_set() or time.monotonic() >= deadline:
                    raise Incomplete("已停止")
                block = response.read(min(left + 1, 128 << 10))
                if not block:
                    break
                left -= len(block)
                if left < 0:
                    raise Incomplete("长度不符")
                digest.update(block)
                out.write(block)
            if left or digest.hexdigest() != item["sha512"]:
                raise Incomplete("校验失败")
        return "已校验"
    except Incomplete as exc:
        return str(exc)
    finally:
        conn.close()


def run(job, chosen, progress, cancel):
    files.require_new(job)
    if shutil.disk_usage(job.parent).free < sum(v["size"] for v in chosen.values()) + (16 << 20):
        raise Refused("候选目录可用空间不足")
    job.mkdir()
    rows, stopped = [], False
    deadline = time.monotonic() + 300
    for i, (project, item) in enumerate(chosen.items(), 1):
        status = "未请求"
        if not stopped and not cancel.wait(.25 if i > 1 else 0) and time.monotonic() < deadline:
            progress(f"下载并校验候选文件　{i} / {len(chosen)}")
            try:
                status = transfer(job, item, cancel, deadline)
            except (HTTPException, OSError):
                status = "连接或写入失败"
            stopped = status in ("限流", "已停止")
        rows.append(dict(project=project, file=item["file"], sha512=item["sha512"],
                         size=item["size"], status=status))
    receipt = dict(rows=rows, received=sum(r["status"] == "已校验" for r in rows))
    files.save(job, job / "collection.json", receipt)
    return dict(receipt, path=str(job))
