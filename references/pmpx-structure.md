# .pmpx 结构速查

`.pmpx` 是 FreeMASTER 3.x 的工程文件，本质是 UTF-8 XML、CRLF 行尾、头尾固定：

```xml
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<xmlarchive schema="65535">
  <main>
    <member name="document" type="CPrjDoc">ObjId0000</member>
  </main>
  <objects>
    <object name="ObjId0000" type="CPrjDoc"> ... </object>
    ...
    <object name="ObjId0041" type="CPrjItemProject"> ... </object>
  </objects>
</xmlarchive>
```

- 所有内容都是 `<objects>` 里平铺的对象，靠 `ObjIdNNNN` 互相引用，**没有嵌套 object**。
- 标签可能带额外属性：`<object name="ObjId0509" type="CObArray" length="6">`。
  按行扫描（`^\s*<object name="ObjId`）解析，别用整行死正则。
- 自闭合对象 `<object ... />` 和空对象 `<object ...></object>` 都合法；新写的空列表用自闭合。

## 对象类型

| 类型 | 作用 | 关键成员 |
|---|---|---|
| `CPrjDoc` | 工程文档 | `variables`：全局变量表（`CObList`） |
| `CPrjDoc_MapFileInfo` | ELF/MAP 设置 | `file_name`（相对工程目录，`.\cmake-build-debug\x.elf`） |
| `CPrjItemProject` | 工程根节点 | `watch_variables`、`child_items`、`column_info`、`variable_info` |
| `CPrjItemBlock` | 一个文件夹 | `name`、`parent_item`、`watch_variables`、`child_items`、`cell_format`、`column_info`、`variable_info` |
| `CObList` / `CObListEx` | 指针列表 | `item0..itemN`，必须从 0 连续 |
| `CMapObToObEx` | 变量 → VarInfo 映射 | `keyN` / `valueN` 成对，从 0 连续 |
| `CObArray` | 数组（列定义） | `index0..indexN` 指向 `CPrjItemBlock_ColInfo` |
| `CVariable` | 一个变量 | 见下表 |
| `CPrjItemBlock_VarInfo` | 行显示信息 | `row_height`、`row_cell_formats`（指向空 `CObArray`） |
| `CPrjItemBlock_CellFormat` | 单元格字体/颜色 | 克隆已有文件夹的即可 |
| `CPrjItemBlock_ColInfo` | 列定义（名称、宽度） | 可被多个文件夹共享，不必复制 |

## CVariable 关键字段

```xml
<object name="ObjId0011" type="CVariable">
  <member name="name" type="string">Fill_CrossAngle</member>
  <member name="unit" type="string"/>
  <member name="period" type="sint32">0</member>
  <member name="address" type="string">Fill_CrossAngle</member>   <!-- 符号或 a.b.c 路径 -->
  <member name="last_addr" type="uint32">0x200000CC</member>      <!-- 0x + 大写十六进制 -->
  <member name="byte_size" type="sint32">4</member>
  <member name="description" type="string">注释</member>
  <member name="treat_as" type="sint32">2</member>                <!-- 0 无符号 / 1 有符号 / 2 浮点 -->
  <member name="type_fmt" type="string">IEEE floating point</member>
  <member name="show_as" type="sint32">4</member>                 <!-- 4 浮点小数 / 0 默认 -->
  ...
</object>
```

- `address` 是 FreeMASTER 解析用的表达式，`last_addr` 只是缓存地址；即使 `last_addr` 旧了，
  连上目标后也会按 ELF 重新解析。
- `byte_size` 必须和真实类型一致，否则读多/读少字节。
- 复制模板后要把 `enum_*`、`filt_*`、`modif_*`、`bit_*` 重置，别继承模板变量的怪设置。
- 整数变量常见组合：`byte_size=4/treat_as=0/show_as=0/type_fmt=""`。

## 文件夹内部

```xml
<object name="ObjId0504" type="CPrjItemBlock">
  <member name="parent_item" type="CObject_ptr">ObjId0041</member>
  <member name="name" type="string">IMU</member>
  <member name="watch_variables" type="CObListEx">ObjId0505</member>
  <member name="watch_functions" type="CObListEx">ObjId0506</member>
  <member name="child_items" type="CObList">ObjId0507</member>
  <member name="cell_format" type="CPrjItemBlock_CellFormat">ObjId0508</member>
  <member name="column_info" type="CObArrayEx">ObjId0509</member>
  <member name="variable_info" type="CMapObToObEx">ObjId0510</member>
  <sub name="watch_views" length="0"/>
</object>
```

注意：

- `watch_variables` 的**对象类型**是 `CObList`，成员声明写 `CObListEx`，两种都要能处理。
- `column_info` 指向 `CObArray`；`length="0"` / 空对象 = 零列 = 表格一片空白。
  新文件夹必须从已有文件夹复制 `index0..N` 引用（ColInfo 对象本身可以共享）。
- `variable_info` 为空不影响显示，但每行会缺行高；建议每个变量都配一个 VarInfo。

## 加一个变量的最小改动集

1. 新建 `CVariable` 对象。
2. `CPrjDoc.variables` 列表追加 `itemN`。
3. 目标 `CPrjItemBlock.watch_variables` 追加 `itemN`。
4. 目标 `CPrjItemBlock.variable_info` 追加 `keyN=变量`、`valueN=VarInfo`。
5. （可选）`CPrjItemProject.watch_variables` 也追加，保证根节点能看到。

改完必须满足：

- `itemN` / `keyN` / `valueN` 从 0 连续，不能有洞；FreeMASTER 可能直接丢弃后面的项。
- 所有 `>ObjIdNNNN<` 引用都能找到对应 `<object name="ObjIdNNNN"`，无悬空。
- 对象 ID 不重复。
- XML 能解析（`xml.etree.ElementTree.fromstring`）。

## 校验代码

```python
import re, collections
import xml.etree.ElementTree as ET

text = open("工程.pmpx", encoding="utf-8", newline="").read()
ET.fromstring(text.encode("utf-8"))

ids = re.findall(r'<object name="(ObjId\d+)"', text)
refs = {"ObjId" + value for value in re.findall(r">ObjId(\d+)<", text)}
print("对象数", len(ids))
print("重复ID", [k for k, v in collections.Counter(ids).items() if v > 1])
print("悬空引用", sorted(refs - set(ids)))
```

## 删除：只撤 watch，别删定义

- **安全**：只改 `watch_variables` 的 item、`variable_info` 的 key/value。工程照常打开，
  变量只是不在面板显示（等效 GUI 的 `Remove From Watch`）。
- **危险**：删 `CVariable` 本体。FreeMASTER 里示波器（`CPrjItemScope`）、Recorder
  （`CPrjItemRS_VarInfo`）等对象按变量引用保存；定义一没，这些配置跟着失效，文件可能
  从几百 KB 掉到一半、工程打不开（2026-10 实测，靠 `.bak` 恢复）。
- 真要删定义：先在 GUI 里把示波器/Recorder 里引用它的条目删掉，再 `remove --purge`；
  本技能脚本会检查是否还有对象引用它，有就保留定义并提示。

## 踩过的坑

1. **FreeMASTER 运行中改文件无效。** 退出时用内存副本覆盖。改前关掉。
2. **CRLF。** 读文件用 `newline=""`，写回保持 `\r\n`；先统一成 `\n` 再拼字符串的脚本，
   写回时一定要把换行还原，否则整段对象会被吞掉。
3. **`--gc-sections`。** 没被引用的全局变量不在 ELF 里；加进工程不只是红色问号：面板会按
   `last_addr` 的旧地址读别的量，看起来“有数但不对”。要保留就在代码里真正引用它
   （`volatile` 不够），否则撤掉条目。
4. **旧 ELF。** 工程指向几个月前的 ELF 时，新变量全红；先确认 `MapFileInfo.file_name`
   指向刚编译的产物，且文件时间对得上。
5. **节点选择。** 根节点和每个文件夹各有一份 watch 列表；只挂一处时，选中另一个节点就看不到。
6. **模板 ID 写死。** 不同工程的 `ObjId` 编号完全不同，不能照抄别的工程的模板 ID；
   按类型/字段自动找模板（本技能脚本已实现）。
7. **新建文件夹不补列。** `column_info` 空 → 零列 → 看起来“变量没加上”。
