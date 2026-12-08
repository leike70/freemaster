#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FreeMASTER (.pmpx) watch 面板管理工具。

.pmpx 是 FreeMASTER 工程的 XML 归档。本工具直接改工程文件，绕过 GUI：

    python fm_watch.py info   -p 工程.pmpx
    python fm_watch.py add    -p 工程.pmpx --elf build/固件.elf --folder IMU -v g_pitch:float:pitch角
    python fm_watch.py remove -p 工程.pmpx -v g_pitch
    python fm_watch.py verify -p 工程.pmpx --elf build/固件.elf
    python fm_watch.py set-elf -p 工程.pmpx --elf build/固件.elf
    python fm_watch.py repair-columns -p 工程.pmpx --folder IMU

设计要点（都是踩过的坑）：
  * 一个变量要同时存在于：CVariable、全局变量表、文件夹 watch 列表、文件夹 variable_info 映射。
  * 新文件夹必须复制已有文件夹的 column_info，否则 watch 表零列，看起来一片空白。
  * 默认同时挂到工程根节点，否则“选中哪个节点就看哪份列表”，很容易以为没加进去。
  * 写文件前检查 FreeMASTER 是否在运行（进程名 pcmaster.exe），运行中它退出时会把旧副本写回。
  * remove 默认只撤 watch 条目；删 CVariable 定义要加 --purge（否则示波器/Recorder 配置可能丢）。
  * 写前用 nm 校验符号在 ELF 里，被 --gc-sections 删掉的变量加进去就是红色问号。
  * 列表 itemN / 映射 keyN+valueN 必须从 0 连续，否则 FreeMASTER 会丢掉后面的项。
  * 对象标签可能带额外属性（如 length="6"），解析按行扫描，不用死正则匹配整行。
"""

from __future__ import annotations

import argparse
import collections
import datetime
import glob
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------- 基本结构

OBJECT_RE = re.compile(r'(?m)^([ \t]*)<object name="(ObjId\d+)" type="([^"]+)"')
NM_NAMES = ("arm-none-eabi-nm", "arm-none-eabi-nm.exe")

# 类型 -> (字节数, treat_as, show_as, type_fmt)
# treat_as: 0 无符号 / 1 有符号 / 2 浮点
TYPES = {
    "float": (4, 2, 4, "IEEE floating point"),
    "u32": (4, 0, 0, ""),
    "s32": (4, 1, 0, ""),
    "u16": (2, 0, 0, ""),
    "s16": (2, 1, 0, ""),
    "u8": (1, 0, 0, ""),
    "s8": (1, 1, 0, ""),
    "u64": (8, 0, 0, ""),
    "s64": (8, 1, 0, ""),
}
TYPE_ALIASES = {
    "float32": "float", "f32": "float", "f": "float",
    "uint32": "u32", "uint": "u32", "int32": "s32", "int": "s32",
    "uint16": "u16", "int16": "s16",
    "uint8": "u8", "bool": "u8", "byte": "u8", "int8": "s8",
}


class FmError(Exception):
    """可预期的失败，打印一行中文原因即可，不抛栈。"""


def fail(message):
    raise FmError(message)


def read_text(path):
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    os.replace(tmp, path)


def xml_escape(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


class Obj:
    __slots__ = ("id", "type", "start", "end", "raw", "indent")

    def __init__(self, oid, otype, start, end, raw, indent):
        self.id = oid
        self.type = otype
        self.start = start
        self.end = end
        self.raw = raw
        self.indent = indent

    def field(self, name):
        pattern = r'<member name="%s" type="[^"]*"(?:/>|>([^<]*)</member>)' % re.escape(name)
        match = re.search(pattern, self.raw)
        if not match:
            return None
        return match.group(1) if match.group(1) is not None else ""

    def ref(self, name):
        value = self.field(name) or ""
        return value if value.startswith("ObjId") else None

    def refs(self, kind="item"):
        return re.findall(r'name="%s\d+" type="CObject_ptr">(ObjId\d+)<' % kind, self.raw)


def parse_objects(text):
    objects = []
    for match in OBJECT_RE.finditer(text):
        indent, oid, otype = match.group(1), match.group(2), match.group(3)
        line_end = text.find("\n", match.end())
        line_end = len(text) if line_end < 0 else line_end
        head = text[match.start():line_end]
        if head.rstrip().endswith("/>"):
            end = line_end
        else:
            close = text.find("</object>", match.end())
            if close < 0:
                fail("对象 %s 没有 </object> 闭合，文件可能已损坏" % oid)
            end = close + len("</object>")
        objects.append(Obj(oid, otype, match.start(), end, text[match.start():end], indent))
    return objects


def set_field(raw, name, value):
    """改一个 member 的值；原字段可能是 <member .../> 自闭合形式。"""
    pattern = re.compile(r'(<member name="%s"(?: type="[^"]*")?)(?:\s*/>|>[^<]*</member>)'
                         % re.escape(name))
    replaced = pattern.sub(lambda m: m.group(1) + ">" + xml_escape(value) + "</member>", raw, count=1)
    if replaced == raw and ('name="%s"' % name) not in raw:
        fail("对象里没有字段 %s，无法写入" % name)
    return replaced


class Project:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        if not os.path.isfile(self.path):
            fail("找不到工程文件：%s" % self.path)
        self.text = read_text(self.path)
        self.reload()

    def reload(self):
        self.objs = parse_objects(self.text)
        self.by_id = {obj.id: obj for obj in self.objs}
        self.eol = "\r\n" if "\r\n" in self.text else "\n"
        indents = collections.Counter(obj.indent for obj in self.objs)
        self.indent = indents.most_common(1)[0][0] if indents else "\t\t"
        numbers = [int(match.group(1)) for match in re.finditer(r'ObjId(\d+)', self.text)]
        highest = (max(numbers) + 1) if numbers else 1
        self._next = max(getattr(self, "_next", 1), highest)

    # -- 基本查询
    def get(self, oid):
        obj = self.by_id.get(oid)
        if obj is None:
            fail("对象 %s 不存在" % oid)
        return obj

    def of_type(self, otype):
        return [obj for obj in self.objs if obj.type == otype]

    def folders(self):
        return self.of_type("CPrjItemBlock")

    def project_node(self):
        nodes = self.of_type("CPrjItemProject")
        if not nodes:
            fail("工程里没有 CPrjItemProject 根节点，不是有效的 FreeMASTER 工程")
        return nodes[0]

    def doc_node(self):
        nodes = self.of_type("CPrjDoc")
        if not nodes:
            fail("工程里没有 CPrjDoc 对象")
        return nodes[0]

    def map_file_node(self):
        nodes = self.of_type("CPrjDoc_MapFileInfo")
        return nodes[0] if nodes else None

    def folder(self, name):
        for obj in self.folders():
            if obj.field("name") == name:
                return obj
        return None

    def variables(self):
        return self.of_type("CVariable")

    def variable_by_address(self, address):
        for obj in self.variables():
            if obj.field("address") == address or obj.field("name") == address:
                return obj
        return None

    def next_ids(self, count):
        """一次预留多个 ID；build 阶段还没写回 text，必须靠计数器占位，否则会重号。"""
        ids = ["ObjId%04d" % (self._next + offset) for offset in range(count)]
        self._next += count
        return ids

    def next_id(self):
        return self.next_ids(1)[0]

    # -- 编辑
    def replace(self, obj, raw):
        self.text = self.text[:obj.start] + raw + self.text[obj.end:]
        self.reload()

    def insert_objects(self, raws):
        close = self.text.rfind("</objects>")
        if close < 0:
            fail("找不到 </objects> 结束标签")
        line_start = self.text.rfind("\n", 0, close) + 1
        ordered = sorted(raws, key=lambda raw: int(OBJECT_RE.match(raw).group(2)[5:]))
        block = self.eol.join(ordered) + self.eol
        self.text = self.text[:line_start] + block + self.text[line_start:]
        self.reload()

    @staticmethod
    def head_of(obj):
        """取 <object ...> 开头；自闭合的要把结尾的 / 去掉，否则拼成员会坏。"""
        head = obj.raw.split(">", 1)[0]
        if head.endswith("/"):
            head = head[:-1]
        return head + ">"

    def rebuild_list(self, obj, refs, kind="item"):
        head = self.head_of(obj)
        if not refs:
            return head[:-1] + "/>"
        lines = [head]
        for index, ref in enumerate(refs):
            lines.append('%s\t<member name="%s%d" type="CObject_ptr">%s</member>'
                         % (obj.indent, kind, index, ref))
        lines.append(obj.indent + "</object>")
        return self.eol.join(lines)

    def rebuild_map(self, obj, pairs):
        head = self.head_of(obj)
        if not pairs:
            return head[:-1] + "/>"
        lines = [head]
        for index, (key, value) in enumerate(pairs):
            lines.append('%s\t<member name="key%d" type="CObject_ptr">%s</member>'
                         % (obj.indent, index, key))
            lines.append('%s\t<member name="value%d" type="CObject_ptr">%s</member>'
                         % (obj.indent, index, value))
        lines.append(obj.indent + "</object>")
        return self.eol.join(lines)

    def new_object(self, oid, otype, members=None, indent=None):
        indent = indent if indent is not None else self.indent
        if not members:
            return '%s<object name="%s" type="%s"/>' % (indent, oid, otype)
        lines = ['%s<object name="%s" type="%s">' % (indent, oid, otype)]
        for name, mtype, value in members:
            lines.append('%s\t<member name="%s" type="%s">%s</member>' % (indent, name, mtype, value))
        lines.append(indent + "</object>")
        return self.eol.join(lines)

    def add_object(self, oid, otype, members=None):
        self.insert_objects([self.new_object(oid, otype, members)])

    def ensure_in_list(self, list_id, ref):
        obj = self.get(list_id)
        refs = obj.refs("item")
        if ref in refs:
            return False
        self.replace(obj, self.rebuild_list(obj, refs + [ref], "item"))
        return True


    # -- 保存
    def validate_xml(self):
        try:
            ET.fromstring(self.text.encode("utf-8"))
        except ET.ParseError as error:
            fail("生成后的 XML 不合法：%s（原文件未改动）" % error)

    def backup(self):
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self.path + ".bak-" + stamp
        index = 1
        while os.path.exists(target):
            target = "%s.bak-%s-%d" % (self.path, stamp, index)
            index += 1
        shutil.copyfile(self.path, target)
        return target

    def save(self, backup=True):
        self.validate_xml()
        path = self.backup() if backup else None
        write_text(self.path, self.text)
        return path


# ---------------------------------------------------------------- ELF 符号

def find_nm(cli_path=None):
    candidates = []
    if cli_path:
        candidates.append(cli_path)
    for name in ("ARM_NM", "ARM_NONE_EABI_NM", "ARM_GCC_BIN"):
        value = os.environ.get(name)
        if value:
            if os.path.isdir(value):
                candidates.extend(os.path.join(value, nm) for nm in NM_NAMES)
            else:
                candidates.append(value)
    for name in NM_NAMES:
        found = shutil.which(name)
        if found:
            candidates.append(found)
    patterns = [
        r"D:\CODE\STM32CubeCLT*\GNU-tools-for-STM32\bin\arm-none-eabi-nm.exe",
        r"C:\ST\STM32CubeCLT*\GNU-tools-for-STM32\bin\arm-none-eabi-nm.exe",
        r"C:\Program Files\STMicroelectronics\STM32CubeCLT*\GNU-tools-for-STM32\bin\arm-none-eabi-nm.exe",
        os.path.expanduser(r"~\STM32Cube\GNU-tools-for-STM32\bin\arm-none-eabi-nm.exe"),
        os.path.expanduser(r"~\.dsh\toolchains\**\arm-none-eabi-nm.exe"),
    ]
    for pattern in patterns:
        candidates.extend(sorted(glob.glob(pattern, recursive=True), reverse=True))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    fail("找不到 arm-none-eabi-nm，请用 --nm 指定，或设置环境变量 ARM_NM")


def read_symbols(elf_path, nm_path=None):
    if not os.path.isfile(elf_path):
        fail("找不到 ELF：%s（先编译一次）" % elf_path)
    nm = find_nm(nm_path)
    result = subprocess.run([nm, elf_path], capture_output=True, text=True, errors="replace")
    if result.returncode != 0:
        fail("解析 ELF 失败：%s" % (result.stderr.strip() or "nm 返回 %d" % result.returncode))
    symbols = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3:
            symbols[parts[2]] = (parts[0], parts[1])
    return symbols


def fmt_address(raw):
    text = str(raw).strip()
    if text.lower().startswith("0x"):
        text = text[2:]
    return "0x" + text.upper()


def symbol_address(symbols, name):
    """支持 a.b.c 形式的结构体成员：取第一段查地址，偏移交给 FreeMASTER 按 ELF 解析。"""
    if name in symbols:
        return fmt_address(symbols[name][0])
    base = name.split(".")[0]
    if base in symbols:
        return fmt_address(symbols[base][0])
    return None


# ---------------------------------------------------------------- 其它检查

def freemaster_running():
    if os.name != "nt":
        return False
    try:
        result = subprocess.run(["tasklist"], capture_output=True, text=True,
                                errors="replace", timeout=15)
    except Exception:
        return False
    listing = result.stdout.lower()
    # FreeMASTER 的可执行文件叫 pcmaster.exe；老版本/别处可能叫 freemaster.exe
    return "pcmaster" in listing or "freemaster" in listing


def guard_write(force=False):
    if freemaster_running() and not force:
        fail("FreeMASTER(pcmaster.exe) 正在运行：它会用内存里的旧工程覆盖脚本修改。\n"
             "       先完全退出 FreeMASTER 再运行；确实要冒险加 --force。")


def parse_type(text):
    key = (text or "float").strip().lower()
    key = TYPE_ALIASES.get(key, key)
    if key not in TYPES:
        fail("未知类型 %r，可用：%s" % (text, ", ".join(sorted(TYPES))))
    return key


def parse_var_specs(raw_specs, spec_file=None):
    """symbol[:type[:描述]]，也支持文件（每行一条，# 注释）。"""
    lines = list(raw_specs or [])
    if spec_file:
        with open(spec_file, "r", encoding="utf-8-sig") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#"):
                    lines.append(line)
    specs = []
    seen = set()
    for line in lines:
        parts = line.split(":", 2)
        symbol = parts[0].strip()
        if not symbol:
            continue
        if len(parts) > 2 and any("\u4e00" <= ch <= "\u9fff" for ch in parts[2]):
            raise SystemExit("错误：变量描述不能用中文（FreeMASTER 会卡死）：%s" % line)
        if symbol in seen:
            continue
        seen.add(symbol)
        type_name = parse_type(parts[1] if len(parts) > 1 else "float")
        description = parts[2].strip() if len(parts) > 2 else ""
        specs.append((symbol, type_name, description))
    if not specs:
        fail("没有要添加的变量（用 -v 或 --vars-file 指定）")
    return specs


# ---------------------------------------------------------------- 变量模板

def choose_template(project, byte_size, treat_as):
    def score(obj):
        size = obj.field("byte_size")
        treat = obj.field("treat_as")
        try:
            size = int(size)
        except (TypeError, ValueError):
            size = -1
        return (0 if size == byte_size else 1,
                0 if treat == str(treat_as) else 1,
                0 if not obj.field("enum_enabled") or obj.field("enum_enabled") == "0" else 1,
                int(obj.id[5:]))
    candidates = [obj for obj in project.variables() if obj.field("byte_size") not in (None, "")]
    if not candidates:
        fail("工程里一个 CVariable 都没有，先用 GUI 建一个变量作模板")
    return sorted(candidates, key=score)[0]


def build_variable(project, template, symbol, address_value, byte_size, type_name, description):
    size, treat_as, show_as, type_fmt = TYPES[type_name]
    new_id = project.next_ids(1)[0]
    raw = template.raw.replace('<object name="%s"' % template.id, '<object name="%s"' % new_id, 1)
    raw = set_field(raw, "name", symbol)
    raw = set_field(raw, "address", symbol)
    raw = set_field(raw, "last_addr", address_value)
    raw = set_field(raw, "byte_size", size)
    raw = set_field(raw, "treat_as", treat_as)
    raw = set_field(raw, "type_fmt", type_fmt)
    raw = set_field(raw, "show_as", show_as)
    raw = set_field(raw, "description", description)
    raw = set_field(raw, "unit", "")
    raw = set_field(raw, "virtual", 0)
    raw = set_field(raw, "bit_shift", 0)
    raw = set_field(raw, "bit_mask", "no mask (-1)")
    raw = set_field(raw, "enum_enabled", 0)
    raw = set_field(raw, "enum", "")
    raw = set_field(raw, "show_max", 0)
    raw = set_field(raw, "show_min", 0)
    raw = set_field(raw, "filt_enabled", 0)
    raw = set_field(raw, "modif_address", "")
    raw = set_field(raw, "modif_last_addr", "0x0")
    return new_id, raw


def build_var_info(project):
    """行信息：行高 15 + 一个空的单元格格式数组（和 GUI 建出来的完全一致）。"""
    info_id, row_id = project.next_ids(2)
    members = [("row_height", "sint32", 15), ("row_cell_formats", "CObArrayEx", row_id)]
    return (info_id,
            project.new_object(info_id, "CPrjItemBlock_VarInfo", members),
            '%s<object name="%s" type="CObArray" length="0"/>' % (project.indent, row_id))


# ---------------------------------------------------------------- 文件夹

def folder_columns(project, folder):
    column_id = folder.ref("column_info")
    return project.get(column_id).refs("index") if column_id else []


def choose_model_folder(project):
    candidates = []
    for folder in project.folders():
        columns = len(folder_columns(project, folder))
        items = len(project.get(folder.ref("watch_variables")).refs("item")) \
            if folder.ref("watch_variables") else 0
        candidates.append((0 if columns else 1, -items, folder.id))
    if not candidates:
        fail("工程里没有 CPrjItemBlock 文件夹可作模板；先在 GUI 里建一个空文件夹")
    return project.get(sorted(candidates)[0][2])


def create_folder(project, name, model=None):
    model = model or choose_model_folder(project)
    project_node = project.project_node()
    folder_id, watch_id, func_id, child_id, cell_id, column_id, info_map_id = project.next_ids(7)

    raw = model.raw.replace('<object name="%s"' % model.id, '<object name="%s"' % folder_id, 1)
    raw = set_field(raw, "name", name)
    raw = set_field(raw, "parent_item", project_node.id)
    for member, target in (("watch_variables", watch_id), ("watch_functions", func_id),
                           ("child_items", child_id), ("cell_format", cell_id),
                           ("column_info", column_id), ("variable_info", info_map_id)):
        if ('name="%s"' % member) in raw:
            raw = set_field(raw, member, target)

    pieces = [raw]
    cell_ref = model.ref("cell_format")
    if cell_ref:
        cell = project.get(cell_ref)
        pieces.append(cell.raw.replace('<object name="%s"' % cell.id,
                                       '<object name="%s"' % cell_id, 1))
    pieces.append(project.new_object(watch_id, "CObList"))
    pieces.append(project.new_object(func_id, "CObList"))
    pieces.append(project.new_object(child_id, "CObList"))
    pieces.append('%s<object name="%s" type="CMapObToObEx"/>' % (project.indent, info_map_id))

    columns = folder_columns(project, model)
    if columns:
        lines = ['%s<object name="%s" type="CObArray" length="%d">'
                 % (project.indent, column_id, len(columns))]
        for index, column in enumerate(columns):
            lines.append('%s\t<member name="index%d" type="CObject_ptr">%s</member>'
                         % (project.indent, index, column))
        lines.append(project.indent + "</object>")
        pieces.append(project.eol.join(lines))
    else:
        pieces.append('%s<object name="%s" type="CObArray" length="0"/>'
                      % (project.indent, column_id))

    project.insert_objects(pieces)
    project.ensure_in_list(project_node.ref("child_items"), folder_id)
    folder = project.folder(name)
    if folder is None:
        fail("创建文件夹 %s 失败" % name)
    return folder, len(columns)


# ---------------------------------------------------------------- 命令实现

def cmd_info(args):
    project = Project(args.project)
    node = project.project_node()
    print("工程      : %s" % project.path)
    print("工程名    : %s" % node.field("name"))
    map_node = project.map_file_node()
    elf_file = map_node.field("file_name") if map_node else None
    print("ELF 路径  : %s" % (elf_file or "(未设置)"))
    if elf_file:
        resolved = os.path.normpath(os.path.join(os.path.dirname(project.path), elf_file))
        print("ELF 存在  : %s" % ("是" if os.path.isfile(resolved) else "否 → " + resolved))
    root_watch = node.ref("watch_variables")
    print("根节点变量: %d" % (len(project.get(root_watch).refs("item")) if root_watch else 0))
    print("变量对象  : %d" % len(project.variables()))
    print("")
    print("%-16s %6s %8s %8s  %s" % ("文件夹", "变量", "列", "行信息", "对象"))
    for folder in project.folders():
        watch = folder.ref("watch_variables")
        info = folder.ref("variable_info")
        print("%-16s %6d %8d %8d  %s" % (
            folder.field("name"),
            len(project.get(watch).refs("item")) if watch else 0,
            len(folder_columns(project, folder)),
            len(project.get(info).refs("key")) if info else 0,
            folder.id))
    return 0


def cmd_add(args):
    project = Project(args.project)
    guard_write(args.force)
    before = project.text
    specs = parse_var_specs(args.var, args.vars_file)
    elf_path = os.path.abspath(args.elf) if args.elf else None
    symbols = read_symbols(elf_path, args.nm) if elf_path else None
    if symbols is None:
        print("[WARN] 没给 --elf：无法校验符号，连接后变量可能显示红色问号")

    missing = []
    if symbols is not None:
        for symbol, _, _ in specs:
            if symbol_address(symbols, symbol) is None:
                missing.append(symbol)
    if missing:
        fail("ELF 里找不到这些符号（多半被 --gc-sections 删了，或没重新编译）：\n       %s\n"
             "       处理：代码里保留一次引用 / 关掉 gc-sections，或换别的变量。"
             % "\n       ".join(missing))

    folder = project.folder(args.folder)
    if folder is None:
        folder, columns = create_folder(project, args.folder)
        print("[OK] 新建文件夹 %s（列数 %d，复制自已有文件夹）" % (args.folder, columns))
    else:
        columns = len(folder_columns(project, folder))
        if columns == 0:
            print("[WARN] 文件夹 %s 的 column_info 是空的，watch 表会零列。"
                  "建议同时跑 repair-columns。" % args.folder)

    folder = project.folder(args.folder)
    watch_list = folder.ref("watch_variables")
    info_map = folder.ref("variable_info")
    if not watch_list or not info_map:
        fail("文件夹 %s 缺少 watch_variables 或 variable_info 成员，工程结构不完整" % args.folder)

    added, skipped, updated = [], [], []
    for symbol, type_name, description in specs:
        size, treat_as, _, _ = TYPES[type_name]
        address = symbol_address(symbols, symbol) if symbols else "0x0"
        variable = project.variable_by_address(symbol)
        if variable is None:
            template = choose_template(project, size, treat_as)
            var_id, raw = build_variable(project, template, symbol, address, size,
                                         type_name, description)
            info_id, info_raw, rows = build_var_info(project)
            project.insert_objects([raw, info_raw, rows])
        else:
            var_id = variable.id
            current = project.get(var_id)
            refreshed = False
            if symbols and "." not in symbol:
                current = project.get(var_id)
                project.replace(current, set_field(current.raw, "last_addr", address))
                refreshed = True
            if args.force:
                current = project.get(var_id)
                raw = set_field(current.raw, "byte_size", size)
                raw = set_field(raw, "treat_as", treat_as)
                raw = set_field(raw, "type_fmt", TYPES[type_name][3])
                raw = set_field(raw, "show_as", TYPES[type_name][2])
                if description:
                    raw = set_field(raw, "description", description)
                project.replace(current, raw)
                updated.append(symbol)
            elif refreshed:
                updated.append(symbol)
            info_id = current_var_info_id(project, var_id)

        global_list = project.doc_node().ref("variables")
        project.ensure_in_list(global_list, var_id)
        added_watch = project.ensure_in_list(watch_list, var_id)
        ensure_map_pair(project, info_map, var_id, info_id)

        root_watch = project.project_node().ref("watch_variables")
        added_root = project.ensure_in_list(root_watch, var_id) if (args.root and root_watch) else False

        if added_watch or added_root:
            added.append(symbol)
        elif variable is not None:
            skipped.append(symbol)

    if project.text == before:
        print("[SKIP] 工程没有变化（变量都已存在），未写文件")
        return 0
    path = project.save()
    print("[OK] 文件夹 %s：新增/挂载 %d 个，已存在 %d 个，更新 %d 个"
          % (args.folder, len(added), len(skipped), len(updated)))
    if args.root:
        print("[OK] 同时挂到工程根节点（不选文件夹也能看到）")
    print("[OK] 备份：%s" % os.path.basename(path))
    return cmd_verify_silent(project)


def delete_objects(project, ids):
    """删对象，但只删已经没有任何引用的；共享的行格式数组不会被误删。"""
    defined = set(project.by_id)
    refs = collections.Counter(match.group(1)
                               for match in re.finditer(r'>(ObjId\d+)<', project.text))
    removable = {oid for oid in ids if oid in defined and refs[oid] == 0}
    if not removable:
        return 0
    kept = [obj for obj in project.objs if obj.id not in removable]
    prefix = project.text[:project.objs[0].start]
    suffix = project.text[project.objs[-1].end:]
    body = project.eol.join(obj.raw for obj in kept)
    project.text = prefix + body + suffix
    project.reload()
    return len(removable)


def current_var_info_id(project, var_id):
    for folder in project.folders():
        info_id = folder.ref("variable_info")
        if not info_id:
            continue
        for key, value in map_pairs(project.get(info_id)):
            if key == var_id:
                return value
    info_id, raw, rows = build_var_info(project)
    project.insert_objects([raw, rows])
    return info_id


def map_pairs(obj):
    keys = dict(re.findall(r'name="key(\d+)" type="CObject_ptr">(ObjId\d+)<', obj.raw))
    values = dict(re.findall(r'name="value(\d+)" type="CObject_ptr">(ObjId\d+)<', obj.raw))
    return [(keys[index], values[index]) for index in sorted(keys, key=int) if index in values]


def ensure_map_pair(project, map_id, key, value):
    obj = project.get(map_id)
    pairs = map_pairs(obj)
    if any(existing_key == key for existing_key, _ in pairs):
        return False
    project.replace(obj, project.rebuild_map(obj, pairs + [(key, value)]))
    return True


def cmd_remove(args):
    """默认只把变量从 watch 列表/映射里撤掉，CVariable 定义保留（安全）。

    删 CVariable 定义有历史事故：FreeMASTER 加载时会连带丢掉示波器/Recorder
    里引用它的配置，文件可能再也打不开。确实要清定义才加 --purge。
    """
    project = Project(args.project)
    guard_write(args.force)
    before = project.text
    unwatched, purged, warned = [], [], []
    global_list_id = project.doc_node().ref("variables")

    for symbol in args.var:
        variable = project.variable_by_address(symbol)
        if variable is None:
            print("[SKIP] 工程里没有变量 %s" % symbol)
            continue

        infos = set()
        for folder in project.folders():
            info_id = folder.ref("variable_info")
            if not info_id:
                continue
            for key, value in map_pairs(project.get(info_id)):
                if key == variable.id:
                    infos.add(value)
        rows = set()
        for info_id in infos:
            info = project.by_id.get(info_id)
            if info:
                rows.update(re.findall(r'name="row_cell_formats" type="CObArrayEx">(ObjId\d+)<',
                                       info.raw))

        # 从所有 watch 列表里撤（全局变量表是定义登记表，保留）
        list_ids = [obj.id for obj in project.objs
                    if obj.type in ("CObList", "CObListEx")
                    and obj.id != global_list_id
                    and variable.id in obj.refs("item")]
        for oid in list_ids:
            obj = project.get(oid)
            refs = obj.refs("item")
            project.replace(obj, project.rebuild_list(
                obj, [ref for ref in refs if ref != variable.id]))

        map_ids = [obj.id for obj in project.of_type("CMapObToObEx")
                   if any(key == variable.id or value == variable.id
                          for key, value in map_pairs(obj))]
        for oid in map_ids:
            obj = project.get(oid)
            pairs = map_pairs(obj)
            project.replace(obj, project.rebuild_map(
                obj, [(key, value) for key, value in pairs
                      if key != variable.id and value != variable.id]))

        if args.purge and global_list_id:
            obj = project.get(global_list_id)
            refs = obj.refs("item")
            if variable.id in refs:
                project.replace(obj, project.rebuild_list(
                    obj, [ref for ref in refs if ref != variable.id]))
            remaining = len(re.findall(r'>%s<' % re.escape(variable.id), project.text))
            if remaining:
                warned.append(symbol)
            else:
                delete_objects(project, {variable.id} | infos | rows)
                purged.append(symbol)
        unwatched.append(symbol)

    if not unwatched:
        print("[SKIP] 没有改动任何变量")
        return 0
    if project.text == before:
        print("[SKIP] 工程没有变化，未写文件")
        return 0
    path = project.save()
    print("[OK] 从 watch 面板撤掉 %d 个变量，备份：%s"
          % (len(unwatched), os.path.basename(path)))
    if purged:
        print("[OK] 其中 %d 个连定义一起删除" % len(purged))
    if warned:
        print("[WARN] 这些变量仍被示波器/Recorder 等对象引用，定义保留：%s"
              % ", ".join(warned))
    if not args.purge:
        print("[INFO] 变量定义还在（全局变量表 + CVariable），只是不在 watch 面板显示。"
              "要连定义删加 --purge。")
    return cmd_verify_silent(project)


def cmd_set_elf(args):
    project = Project(args.project)
    guard_write(args.force)
    elf_path = os.path.abspath(args.elf)
    if not os.path.isfile(elf_path):
        fail("ELF 不存在：%s" % elf_path)
    map_node = project.map_file_node()
    if map_node is None:
        fail("工程里没有 CPrjDoc_MapFileInfo 对象，无法设置 ELF")
    base = os.path.dirname(project.path)
    try:
        relative = os.path.relpath(elf_path, base)
        if relative.startswith(".."):
            stored = elf_path
        else:
            stored = ".\\" + relative.replace("/", "\\")
    except ValueError:
        stored = elf_path
    project.replace(map_node, set_field(map_node.raw, "file_name", stored))
    project.save()
    print("[OK] ELF 路径已改为：%s" % stored)
    return 0


def cmd_repair_columns(args):
    project = Project(args.project)
    guard_write(args.force)
    before = project.text
    folder = project.folder(args.folder)
    if folder is None:
        fail("找不到文件夹 %s" % args.folder)
    model = project.folder(args.model) if args.model else choose_model_folder(project)
    if model is None or model.id == folder.id:
        fail("找不到可用的列模板文件夹")
    columns = folder_columns(project, model)
    if not columns:
        fail("模板文件夹 %s 没有列定义" % model.field("name"))

    column_id = folder.ref("column_info")
    existing = project.get(column_id).refs("index") if (column_id and column_id in project.by_id) else []
    if existing and not args.replace:
        fail("文件夹 %s 已有 %d 列定义；确实要换成模板的 %d 列就加 --replace"
             % (args.folder, len(existing), len(columns)))

    owner = column_id or project.next_id()
    lines = ['%s<object name="%s" type="CObArray" length="%d">'
             % (project.indent, owner, len(columns))]
    for index, column in enumerate(columns):
        lines.append('%s\t<member name="index%d" type="CObject_ptr">%s</member>'
                     % (project.indent, index, column))
    lines.append(project.indent + "</object>")
    raw = project.eol.join(lines)

    if column_id and column_id in project.by_id:
        project.replace(project.get(column_id), raw)
    else:
        if column_id is None:
            folder = project.folder(args.folder)
            project.replace(folder, set_field(folder.raw, "column_info", owner))
        project.insert_objects([raw])

    if project.text == before:
        print("[SKIP] 列定义已经是模板的 %d 列，未写文件" % len(columns))
        return 0
    project.save()
    print("[OK] %s 的列定义已设为 %d 列（复制自 %s）"
          % (args.folder, len(columns), model.field("name")))
    return 0


def cmd_verify(args):
    project = Project(args.project)
    errors, warnings = check_project(project, args.elf, args.nm)
    report(project, errors, warnings)
    return 1 if errors else 0


def cmd_verify_silent(project):
    errors, warnings = check_project(project, None, None)
    if errors:
        print("[FAIL] 校验不通过：")
        for message in errors[:10]:
            print("       - " + message)
        return 1
    if warnings:
        for message in warnings[:10]:
            print("[WARN] " + message)
    return 0


def check_archive(root, errors):
    if root.tag != "xmlarchive" or len(root.findall("main")) != 1 or len(root.findall("objects")) != 1:
        errors.append("归档结构错误：<xmlarchive> 下必须各有一个 <main> 和 <objects>")
        return
    archived = set(root.find("objects").findall("object"))
    outside = [obj.get("name", "<未命名>") for obj in root.iter("object") if obj not in archived]
    if outside:
        errors.append("对象不在 <objects> 容器的直接子层：" + ", ".join(outside))


def check_global_variables(project, errors):
    variables = project.variables()
    if not variables:
        return
    document = next(iter(project.of_type("CPrjDoc")), None)
    variable_list = project.by_id.get(document.ref("variables")) if document else None
    if variable_list is None or variable_list.type not in ("CObList", "CObListEx"):
        errors.append("CPrjDoc.variables 未指向有效的全局变量表")
        return
    registered = set(variable_list.refs("item"))
    missing = [variable.id for variable in variables if variable.id not in registered]
    if missing:
        errors.append("全局变量表 %s 未登记 CVariable：%s" % (variable_list.id, ", ".join(missing)))


def check_tree_links(project, errors):
    children_by_parent = {}
    for parent in project.objs:
        child_list = project.by_id.get(parent.ref("child_items"))
        if child_list is None:
            continue
        children = set(child_list.refs("item"))
        children_by_parent[parent.id] = children
        for child_id in sorted(children):
            child = project.by_id.get(child_id)
            if child is not None and child.ref("parent_item") != parent.id:
                errors.append("%s 的 parent_item 未指回父节点 %s" % (child.id, parent.id))

    for child in project.objs:
        if child.type == "CPrjItemProject":
            continue
        parent_id = child.ref("parent_item")
        if parent_id and child.id not in children_by_parent.get(parent_id, ()):
            errors.append("父节点 %s 的 child_items 未登记 %s" % (parent_id, child.id))
        elif not parent_id and child.type == "CPrjItemScope":
            errors.append("示波器 %s 缺少 parent_item" % child.id)


def check_project(project, elf_path=None, nm_path=None):
    errors, warnings = [], []
    try:
        root = ET.fromstring(project.text.encode("utf-8"))
    except ET.ParseError as error:
        errors.append("XML 解析失败：%s" % error)
        return errors, warnings

    check_archive(root, errors)
    check_global_variables(project, errors)
    check_tree_links(project, errors)

    ids = [obj.id for obj in project.objs]
    for oid, count in collections.Counter(ids).items():
        if count > 1:
            errors.append("对象 ID 重复：%s 出现 %d 次" % (oid, count))

    defined = set(ids)
    referenced = {"ObjId" + value for value in re.findall(r">ObjId(\d+)<", project.text)}
    dangling = sorted(referenced - defined)
    if dangling:
        errors.append("悬空引用（指向不存在的对象）：%s" % ", ".join(dangling[:8]))

    for obj in project.objs:
        if obj.type in ("CObList", "CObListEx"):
            indices = [int(match) for match in re.findall(r'name="item(\d+)" type="CObject_ptr">', obj.raw)]
            if indices != list(range(len(indices))):
                errors.append("%s 的 item 序号不连续：%s" % (obj.id, indices[:12]))
        if obj.type == "CMapObToObEx":
            keys = sorted(int(match) for match in re.findall(r'name="key(\d+)" type="CObject_ptr">', obj.raw))
            values = sorted(int(match) for match in re.findall(r'name="value(\d+)" type="CObject_ptr">', obj.raw))
            if keys != values or keys != list(range(len(keys))):
                errors.append("%s 的 key/value 不成对或不连续" % obj.id)

    for folder in project.folders():
        name = folder.field("name")
        watch_id = folder.ref("watch_variables")
        refs = project.get(watch_id).refs("item") if watch_id else []
        columns = len(folder_columns(project, folder))
        info_id = folder.ref("variable_info")
        pairs = dict(map_pairs(project.get(info_id))) if info_id else {}
        if columns == 0:
            warnings.append("文件夹 %s 的 column_info 为 0 列，watch 表会空白 → 跑 repair-columns" % name)
        no_info = [ref for ref in refs if ref not in pairs]
        if no_info:
            warnings.append("文件夹 %s 有 %d 个变量缺 variable_info（行格式）" % (name, len(no_info)))
        duplicates = [ref for ref, count in collections.Counter(refs).items() if count > 1]
        if duplicates:
            warnings.append("文件夹 %s 里有重复变量：%s" % (name, ", ".join(duplicates[:5])))

    map_node = project.map_file_node()
    elf_file = map_node.field("file_name") if map_node else None
    if not elf_file:
        warnings.append("工程没有设置 ELF（MAP file），连接时变量名解析不出地址")
    else:
        resolved = os.path.normpath(os.path.join(os.path.dirname(project.path), elf_file))
        if not os.path.isfile(resolved):
            errors.append("ELF 路径失效：%s → 用 set-elf 修正" % resolved)

    if elf_path:
        symbols = read_symbols(elf_path, nm_path)
        missing = []
        for variable in project.variables():
            address = variable.field("address")
            if address and symbol_address(symbols, address) is None:
                missing.append(address)
        if missing:
            warnings.append("这些变量在 ELF 里没有符号（会显示红色问号）：%s"
                            % ", ".join(missing[:12]))
    return errors, warnings


def scan_cjk(project):
    """返回 (中文字符总数, 前若干段原文)；没有中文返回 None。"""
    try:
        raw = open(project.path, "rb").read().decode("utf-8", "replace")
    except (OSError, AttributeError):
        return None
    chunks = re.findall(r"[\u4e00-\u9fff][^<>\"]*", raw)
    total = sum(len(c) for c in chunks)
    if not total:
        return None
    return (total, chunks)


def report(project, errors, warnings):
    print("工程：%s" % project.path)
    print("%-16s %6s %6s %8s" % ("文件夹", "变量", "列", "行信息"))
    for folder in project.folders():
        watch = folder.ref("watch_variables")
        info = folder.ref("variable_info")
        print("%-16s %6d %6d %8d" % (
            folder.field("name"),
            len(project.get(watch).refs("item")) if watch else 0,
            len(folder_columns(project, folder)),
            len(project.get(info).refs("key")) if info else 0))
    print("")
    if errors:
        print("错误 %d 条：" % len(errors))
        for message in errors:
            print("  ✗ " + message)
    else:
        print("错误：无")
    cjk = scan_cjk(project)
    if cjk:
        warnings.append("面板里有 %d 个中文字符（FreeMASTER 在部分机器上会卡死）：%s"
                        % (cjk[0], "、".join(cjk[1][:5])))
    if warnings:
        print("提示 %d 条：" % len(warnings))
        for message in warnings:
            print("  ! " + message)
    print("")
    print("结论：%s" % ("不通过" if errors else "通过"))


def build_parser():
    parser = argparse.ArgumentParser(description="FreeMASTER .pmpx watch 面板工具")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("info", help="查看工程结构")
    p.add_argument("-p", "--project", required=True)
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("add", help="加变量（自动建文件夹/挂根节点）")
    p.add_argument("-p", "--project", required=True)
    p.add_argument("--elf", help="用来校验符号的 ELF")
    p.add_argument("--nm", help="arm-none-eabi-nm 路径")
    p.add_argument("--folder", required=True, help="目标文件夹名")
    p.add_argument("-v", "--var", action="append", default=[], help="符号[:类型[:描述]]")
    p.add_argument("--vars-file", help="变量清单文件，每行 符号[:类型[:描述]]")
    p.add_argument("--no-root", dest="root", action="store_false", help="不挂到工程根节点")
    p.add_argument("--force", action="store_true", help="FreeMASTER 在运行时也继续")
    p.set_defaults(func=cmd_add, root=True)

    p = sub.add_parser("remove", help="把变量从 watch 面板撤掉（默认保留定义）")
    p.add_argument("-p", "--project", required=True)
    p.add_argument("-v", "--var", action="append", required=True)
    p.add_argument("--purge", action="store_true",
                   help="连 CVariable 定义一起删（有风险：示波器/Recorder 配置可能丢）")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("verify", help="校验对象图/列表/列定义/ELF 路径")
    p.add_argument("-p", "--project", required=True)
    p.add_argument("--elf", help="顺便校验符号是否都在 ELF 里")
    p.add_argument("--nm")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("set-elf", help="修正工程里的 ELF/MAP 路径")
    p.add_argument("-p", "--project", required=True)
    p.add_argument("--elf", required=True)
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_set_elf)

    p = sub.add_parser("repair-columns", help="给零列的文件夹补列定义")
    p.add_argument("-p", "--project", required=True)
    p.add_argument("--folder", required=True)
    p.add_argument("--model", help="列模板文件夹（默认自动挑）")
    p.add_argument("--replace", action="store_true", help="已有列定义也强行替换")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_repair_columns)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except FmError as error:
        print("[FAIL] " + str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
