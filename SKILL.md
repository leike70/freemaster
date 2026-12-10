---
name: freemaster
description: 修改与校验 FreeMASTER 工程（.pmpx）：增删 watch 变量、建分组、设可写调参变量、加示波器、刷新重编译后的数组绝对地址，以及排查面板空白、红色问号、符号缺失或 ELF 路径失效。
---

# FreeMASTER 工程操作指南

优先使用 `scripts/fm_watch.py` 修改 `.pmpx`（UTF-8 XML 归档、CRLF 行尾），不要用 XML 库整体序列化回写工程（会重排丢缩进或把对象插到 `</objects>` 外致工程打不开）。脚本路径：`~/.gemini/config/skills/freemaster/scripts/fm_watch.py`。

## 四条硬前提

1. **退出进程再改**：写 `.pmpx` 前确认 `pcmaster.exe` 未运行，否则 GUI 保存或退出时会用内存副本覆盖修改。
2. **先编译再同步**：固件开启 `--gc-sections` 时未引用全局变量不在 ELF 中（要保留需在代码留一次引用，光加 `volatile` 无效）；每次重编译后以新 ELF 校验，避免符号缺失或绝对地址漂移读错内存。
3. **ELF 路径有效**：`.pmpx` 中 `CPrjDoc_MapFileInfo.file_name` 指向当前 ELF，改工程名或构建目录后用 `set-elf` 同步。
4. **仅用英文 ASCII**：分组名、变量名、描述、单位一律英文，任何中文字符都会致 FreeMASTER 卡死。已有残留中文可文本替换并用 `newline=""` 保持 CRLF 写回后校验：
   ```python
   import io, xml.etree.ElementTree as ET
   s = io.open("工程.pmpx", encoding="utf-8", newline="").read()
   s = s.replace("旧中文", "EnglishName")
   ET.fromstring(s.encode("utf-8"))
   io.open("工程.pmpx", "w", encoding="utf-8", newline="").write(s)
   ```

## 命令速查

```powershell
$FM = "$HOME\.gemini\config\skills\freemaster\scripts\fm_watch.py"

python $FM info -p 工程.pmpx
python $FM add -p 工程.pmpx --elf build/固件.elf --folder GroupName --no-root -v "sym:type:english desc"
python $FM remove -p 工程.pmpx -v sym
python $FM verify -p 工程.pmpx --elf build/固件.elf
python $FM set-elf -p 工程.pmpx --elf build/固件.elf
python $FM repair-columns -p 工程.pmpx --folder GroupName
```

- 变量格式：`符号[:类型[:英文描述]]`（`-v` 可重复，或 `--vars-file`）；类型：`float`（默认 4B）、`u32`/`s32`（4B）、`u16`/`s16`（2B）、`u8`/`s8`（1B，`bool` 用 `u8`）。
- 结构体成员可写全路径（如 `Cfg.Fire.BiasAngle`）：地址按首段符号查，成员偏移由 FreeMASTER 按 ELF 解析。
- 常用选项：`--no-root` 仅挂子分组不挂根节点；`--force` 覆盖已有变量类型/描述；删变量默认用 `remove`（不加 `--purge`，避免删 `CVariable` 本体破坏示波器/Recorder 引用）。`add` 自动备份 `.pmpx.bak-*`、复制列定义并校验 XML。

## 高频实战操作

- **可写调参变量与验证陷阱**：对应 `CVariable` 的 `modif_mode` 与 `modif_set_mode` 同时设为 `1`（可选 `modif_set_min/max/step`）。固件“写即清零”的触发量在面板上看似写不进，须配单增计数器或状态字验证写入生效。
- **数组元素（绝对地址）**：FreeMASTER 不展开数组下标，需用 `arm-none-eabi-nm -S -n <elf>` 查基址加元素偏移，将 `address` 与 `last_addr` 设为大写十六进制（如 `0x20000A00`）；重编译导致 `.bss`/`.data` 偏移时同步刷新。
- **对象挂载与结构铁律**：新增对象必须插在 `</objects>` 之前、`CVariable` 同步登记进全局变量表 `CPrjDoc.variables`、`CPrjItemBlock` 的 `parent_item` 与父块 `child_items` 互指、`itemN`/`keyN` 从 0 连续、分组 `column_info` 非空。
- **克隆扩展与无界面加载验证**：通过 `fm_watch.Project` 克隆同类对象并分配全局唯一新 `ObjId`（如示波器 `CPrjItemScope` 须保留全部 6 个 `yblock0..5_info` 且 `scope_period` 单位为秒、位掩码 `bit_mask`/`bit_shift`、控制页 `CPrjDoc.html_control_page`），改完跑 `verify` 通过；如需验证 GUI 加载，可命令行启动 `pcmaster.exe "<工程绝对路径>"` 检查窗口标题后 `taskkill /F /IM pcmaster.exe /T`（不会回写文件）。

## 故障速查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 面板空白无列头 | 分组 `column_info` 为空 | `repair-columns --folder 名称` |
| 红色问号 / Missing Symbol | 符号被 `--gc-sections` 删掉或 ELF 过旧 | 重编译并保留引用；废弃项用 `remove` |
| 有数但不更新 | `period=0`（不自动刷新）或目标未运行/未连线 | 设正采样周期（ms）并检查通信 |
| 读数错乱 | 绝对地址重编译漂移或读了旧 `last_addr` | 用 `arm-none-eabi-nm` 核对并刷新地址 |
| 改完无效被还原 | `pcmaster.exe` 运行中覆盖了文件 | 完全退出 `pcmaster.exe` 后重跑 |
| Invalid ELF or MAP | `CPrjDoc_MapFileInfo.file_name` 失效 | `set-elf -p 工程.pmpx --elf <新ELF>` |
| 删/改后工程打不开 | 用了 `--purge` 或插入到了 `</objects>` 外 / `ObjId` 重复 | 从 `.pmpx.bak-*` 恢复，用 `fm_watch.Project` 克隆 |

## 详参索引（按需查阅）

- `references/pmpx-structure.md`：对象字段表与结构校验代码
- `references/features.md`：示波器、`pcm` 控制页 API 与环形缓冲替代方案
