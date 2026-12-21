"""Read a single integrated-server session. Keep only event states, never raw log lines."""
import re

from . import files

HEADER = re.compile(r"^\[(?:\d{4}-\d\d-\d\d )?\d\d:\d\d:\d\d(?:[.,]\d+)?\] "
                    r"\[([^]\r\n]{1,128})/([A-Z]+)\]: (.*)$")
JOIN = re.compile(r"[A-Za-z0-9_]{1,16} joined the game")
SAVE = "ThreadedAnvilChunkStorage: All dimensions are saved"
STOP_ERROR = "Exception stopping the server"
FRAME = re.compile(r"\s+at [^\s(]+\([^\r\n]*")
DH = ".distanthorizons."
METHOD = ".ServerLevelWrapper.getWorldFolderName("
LABELS = {
    "saved": ("已记录关服保存", "已看到进入世界、停止服务器和全部维度保存记录。仍需重开副本检查物品。"),
    "stop_after_save": ("保存后出现关服异常", "已看到关服保存记录。请保留备份，用副本再次进入世界并核对库存。"),
    "stop_before_save": ("关服异常时未确认保存", "请保留当前副本和旧备份。日志无法证明存档是否完整。"),
    "incomplete": ("关服记录不完整", "请检查是否选中了退出游戏后的完整单次日志。不要据此判断丢档。"),
    "multiple": ("日志包含多次会话", "请提供只包含一次进世界和关服过程的日志，避免把不同会话拼在一起。"),
    "fatal": ("发现致命错误", "请保留备份和原日志，先排查致命错误，再在独立副本中重试。"),
}
DH_NOTE = "关服异常堆栈包含 Distant Horizons 的世界目录读取方法，单凭这一行无法确定原因。"


def classify(lines):
    stage = 0
    started = stopped = multiple = fatal = dh = False
    error = None
    trace = False
    for line in lines:
        match = HEADER.fullmatch(line.rstrip("\r\n"))
        if not match:
            if trace and FRAME.fullmatch(line.rstrip("\r\n")):
                method = line.split("(", 1)[0] + "("
                if DH in method and method.endswith(METHOD):
                    dh = True
            elif not re.match(r"^(?:Caused by: )?[\w.$]+(?:Error|Exception)(?::|$)", line):
                trace = False
            continue
        trace = False
        thread, level, message = match.groups()
        if level == "FATAL":
            fatal = True
        if thread != "Server thread":
            continue
        if level == "ERROR" and message == STOP_ERROR:
            if error is None:
                error = "stop_after_save" if stage == 3 else "stop_before_save"
            trace = True
        elif level == "INFO":
            if message.startswith("Starting integrated minecraft server version "):
                multiple |= started or stage > 0 or stopped or error is not None
                started = True
            elif JOIN.fullmatch(message):
                multiple |= stopped or error is not None
                stage = 1
            elif message == "Stopping server":
                multiple |= stopped
                stopped = True
                if stage == 1:
                    stage = 2
            elif stage == 2 and message == SAVE:
                stage = 3
    state = error or ("saved" if stage == 3 else "incomplete")
    if multiple:
        state = "multiple"
    if fatal:
        state = "fatal"
    return {"state": state, "dh": dh}


MAX_TOTAL = 64 << 20
MAX_LINE = 256 << 10


def _lines(stream):
    total = 0
    while chunk := stream.readline(MAX_LINE + 1):
        if len(chunk) > MAX_LINE:
            raise files.Refused("日志单行超过 256 KiB")
        if b"\0" in chunk:
            raise files.Refused("日志中含有空字节，请选择未压缩文本")
        encoding = "utf-8-sig" if total == 0 else "utf-8"
        total += len(chunk)
        if total > MAX_TOTAL:
            raise files.Refused("日志超过 64 MiB")
        try:
            yield chunk.decode(encoding)
        except UnicodeDecodeError:
            raise files.Refused("日志需要使用 UTF-8 编码") from None


def inspect_log(path):
    if path.suffix.lower() not in (".log", ".txt"):
        raise files.Refused("仅支持 .log 或 .txt 日志文件")
    try:
        path = files.directory(path.parent) / path.name
        with files.reader(path) as stream:
            lines = _lines(stream)
            result = classify(lines)
            for _ in lines:
                pass
            return result
    except (OSError, files.Refused):
        raise files.Refused("请关闭游戏，选择完整、未压缩的本地 UTF-8 日志。"
                            "文件上限 64 MiB，单行上限 256 KiB。") from None


def summary(path):
    result = inspect_log(path)
    title, advice = LABELS[result["state"]]
    return dict(result, title=title, advice=advice, note=DH_NOTE if result["dh"] else "")
