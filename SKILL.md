---
name: freemaster
description: 用于改 FreeMASTER 工程（.pmpx）：加、删、修 watch 变量，建功能分组，加示波器（Scope）、加可写变量、加位显示与枚举，配置 HTML 控制页，排查面板空白、变量前面红色问号、变量加了不显示、连接时弹 "ELF Missing Symbol Definitions" 或 "Invalid ELF or MAP file name"。用户说「加 watch 面板」「往 FreeMASTER 加变量」「加个示波器」「加分组」「面板没显示」「变量红了」「变量改不了」时触发。
---

# FreeMASTER 面板与工程工具

`.pmpx` 是 XML 归档，改它不用开 GUI；但变量必须同时挂在四个地方，缺一个就空白或报错。用
`scripts/fm_watch.py` 一次做完，别手工抠 XML。

## 0. 四条铁律

1. **改前完全退出 FreeMASTER（进程名 `pcmaster.exe`）。** 它只在启动时读工程，保存时把
   内存里的整份快照写回，脚本改的 watch 条目甚至变量定义都会被覆盖。症状：脚本改了，
   面板永远是旧的；`.pmpx` 修改时间被改回去。
2. **先编译。** 固件用 `--gc-sections` 时，没被引用的全局变量根本不在 ELF 里。加进去不只是
   红色问号：`last_addr` 是旧的，面板会**按错地址读别的量**。要保留就在代码里留一次引用
   （`if (flag) g_x++;`，光加 `volatile` 没用），不要了就撤掉。
3. **工程里的 ELF 路径必须指向当前 ELF。** 改工程名、换构建目录后，`.pmpx` 里
   `CPrjDoc_MapFileInfo.file_name` 会失效，连接弹 `Invalid ELF or MAP file name specified`。
   课程工程那种“ELF 静态副本”也一样：每次重编译要同步。
4. **面板里不能有中文。** 变量描述、注释、单位、分组名一律用英文——中文（哪怕只是一个
   `度`）会让 FreeMASTER 卡死。三层防线都已落地：`add` 遇到中文描述直接报错；`verify`/`info`
   会报「面板里有 N 个中文字符」；已经写进工程的中文用下面这段一次换掉：

   ```python
   import io
   s = io.open("工程.pmpx", encoding="utf-8", newline="").read()
   s = s.replace("底座调平-在线", "Leveling-Online").replace("pitch角(度)", "pitch (deg)")
   io.open("工程.pmpx", "w", encoding="utf-8", newline="").write(s)
   ```

   改完先 `xml.etree.ElementTree.fromstring` 过一遍，再跑 `verify` 确认归零。

## 1. 标准流程

```bash
SKILL=~/.dsh/skills/freemaster

# 1) 看现状：所有文件夹、变量数、列数、ELF 路径是否有效
python $SKILL/scripts/fm_watch.py info -p 工程.pmpx

# 2) 加变量（文件夹不存在会自动建，并复制列定义；默认同时挂根节点）
python $SKILL/scripts/fm_watch.py add -p 工程.pmpx --elf build/固件.elf --folder IMU \
    -v "g_imuPitchDeg:float:pitch角" \
    -v "g_imuUpdateCount:u32:采样计数"

# 3) 校验（对象图、列表连续性、列定义、ELF 路径、符号）
python $SKILL/scripts/fm_watch.py verify -p 工程.pmpx --elf build/固件.elf

# 4) 打开 FreeMASTER 验收（第 6 节）
```

`add` 自动做这些事：备份 `.pmpx` → 校验符号 → 建文件夹（复制已有文件夹的列定义和单元格格式）
→ 建 `CVariable`/`VarInfo` → 挂全局变量表、文件夹 watch 列表、文件夹 `variable_info` 映射、
工程根节点 watch 列表 → 校验 XML 与引用完整性 → 原子写回。已存在的变量只补挂载，不重复建。

## 2. 变量写法与类型

`符号[:类型[:描述]]`，`-v` 可重复，或 `--vars-file vars.txt`（一行一个，`#` 注释）。

| 类型 | 字节 | 说明 |
|---|---|---|
| `float`（默认） | 4 | IEEE 浮点，显示 4 位小数 |
| `u32` / `s32` | 4 | 无符号 / 有符号整数 |
| `u16` / `s16` | 2 | |
| `u8` / `s8` | 1 | `bool` 按 `u8` |

结构体成员写全路径，例如 `DartParaSet_DebugPara.Fire.BiasAngle`：地址按第一段符号查，
成员偏移由 FreeMASTER 自己按 ELF 解析。

**描述和文件夹名一律用英文。** 实测过：面板里的中文（变量描述、注释、分组名）在部分机器上会让 FreeMASTER 卡死；已经写进去的中文用脚本 `python - <<'PY'` 批量替换成英文即可，改完 XML 仍要能解析。

## 3. 命令速查

| 命令 | 用途 |
|---|---|
| `info -p X.pmpx` | 文件夹/变量/列/行信息、根节点变量数、ELF 路径是否存在 |
| `add -p X.pmpx --elf X.elf --folder 名字 -v ...` | 加变量，自动建文件夹、补列、挂根节点 |
| `add ... --no-root` | 只挂文件夹，不挂根节点 |
| `add ... --force` | 覆盖已有变量的类型/描述；也用于 FreeMASTER 在运行时强行改（不推荐） |
| `remove -p X.pmpx -v 符号` | **只撤 watch 条目**（文件夹 + 根节点 + 映射），CVariable 定义保留 |
| `remove ... --purge` | 连 CVariable 定义一起删；有风险，见第 5 节 |
| `verify -p X.pmpx --elf X.elf` | 报错误/提示，错误时退出码 1 |
| `set-elf -p X.pmpx --elf X.elf` | 修正工程里的 ELF/MAP 路径 |
| `repair-columns -p X.pmpx --folder 名字 [--model 模板文件夹]` | 文件夹零列时补列；`--replace` 覆盖已有列 |

## 4. 为什么一个变量要挂四个地方

```
CPrjDoc.variables（全局变量表）        ← 变量定义登记表（不是面板内容）
CPrjItemProject.watch_variables       ← 根节点选中的 watch 列表
CPrjItemProject.child_items           ← 工程树里的文件夹
  CPrjItemBlock(IMU).watch_variables  ← 这个文件夹选中的 watch 列表
  CPrjItemBlock(IMU).variable_info    ← 变量 → 行格式(VarInfo) 映射
  CPrjItemBlock(IMU).column_info      ← 表格列定义（空 = 零列 = 一片空白）
CVariable                             ← 变量对象本身
CPrjItemBlock_VarInfo                 ← 行高 / 单元格格式
```

两个容易混的点：

- **“变量定义” ≠ “进 watch 面板”。** 定义在不在看全局表/CVariable；面板里有没有看
  `watch_variables`。排查“FreeMASTER 里怎么没有 XXX”，先看它在不在某个 watch 列表。
- **根节点和每个文件夹各有一份 watch 列表，互不共享。** 只挂进 `IMU`，选中根节点就看不到。

## 5. 症状对照

| 现象 | 原因 | 处理 |
|---|---|---|
| watch 表一片空白，连列头都没有 | 文件夹 `column_info` 是空数组 | `repair-columns --folder 名字` |
| 变量行前面红色问号，连接弹 `ELF Missing Symbol Definitions` | 符号不在 ELF（`--gc-sections` 删了，或 ELF 是旧的） | 重新编译；代码里保留引用；不需要就 `remove` |
| 值明显不对、和变量无关 | 符号已不存在，面板按旧 `last_addr` 读了别的量 | 同上；`verify --elf` 找出来 |
| 变量加了，面板里看不到 | 选中的节点不对；或只挂了一处 | `info` 看各节点变量数；`add` 默认两边都挂 |
| 脚本改了，FreeMASTER 里还是旧的 | FreeMASTER 没退，保存时覆盖了文件 | 完全退出 `pcmaster.exe` 后重跑 |
| 弹 `Invalid ELF or MAP file name specified` | 工程里 ELF 路径失效 | `set-elf` |
| 有数但不刷新 | 没连接 / 采样周期 0 / 目标没 RUN | GUI 里看连接状态和采样设置 |
| 删完变量工程打不开 | 删了 `CVariable` 定义，示波器/Recorder 配置一起丢了 | 用 `.bak-时间戳` 恢复；以后只 `remove`（不加 `--purge`） |

**`--purge` 的风险**：删 `CVariable` 本体时，FreeMASTER 里引用它的示波器/Recorder 配置会一起
失效，文件可能从几百 KB 掉到一半、再也打不开（2026-10 实测，靠 `.bak` 救回）。只改 watch
条目是安全的。真不要这个变量了，也建议先在 GUI 里从示波器/Recorder 删掉引用。

## 6. 验收清单（改完必须做）

1. 左侧工程树出现目标文件夹。
2. watch 表**有列头**（Name / Value / Unit / Period / Comment）。
3. 变量行**没有红色问号**。
4. 连接后 Value 有数，`g_xxxCount` 这类计数器会涨。
5. 不选文件夹、直接选工程根节点，也能看到同一批变量。
6. 有示波器/Recorder 的话，打开确认曲线还在。

## 7. GUI 手动加（脚本不可用时）

1. 打开 `.pmpx`，先确认 `Project → Options → MAP file` 指向当前 ELF。
2. 工程树右键 `New item` 建文件夹；右键文件夹 `Add Watch Variable`；表里双击空行也行。
3. 输入符号名（结构体成员写全路径），类型从 ELF 读，不对就手选 Float / Unsigned。
4. `Ctrl+S` 保存。
5. 只是“暂时不想看”某一行：选中行 → 右键 `Remove From Watch`，别删变量定义。
6. 新文件夹如果表是空白：到已有文件夹里复制列设置，或回来跑 `repair-columns`。

## 8. 脚本说明

- 路径：`scripts/fm_watch.py`，只依赖 Python 3 标准库。
- 找 `arm-none-eabi-nm`：`--nm` → `ARM_NM` 环境变量 → PATH → `D:\CODE\STM32CubeCLT*\...` → `C:\ST\...`。
- 写文件前自动备份 `工程.pmpx.bak-YYYYmmdd-HHMMSS`（同秒重名自动加序号），先校验 XML 再原子替换。
- 无变化时不写文件、不产生备份。
- 写操作前检测 `pcmaster.exe` / `freemaster.exe` 是否在运行，在运行就拒绝（`--force` 可跳过）。
- 可以命令行打开工程做加载验证：`pcmaster.exe "D:\path\工程.pmpx"`，用
  `powershell -Command "Get-Process pcmaster | Select MainWindowTitle"` 看标题栏是否是
  `工程.pmpx - FreeMASTER`；验证完 `taskkill /F /IM pcmaster /T`，它不会写回文件。

## 9. 加别的功能（不只变量）

面板上的一切都是对象树上的对象。加功能 = **克隆同类对象 + 换 ObjId + 挂引用**，不用点 GUI。

| 想加 | 对象 | 要点 |
|---|---|---|
| 示波器 | `CPrjItemScope` + N×`CPrjItemRS_VarInfo` + 6×`CPrjItemRS_YBlockInfo` | 整段克隆；`scope_period` 单位是**秒**；VarInfo 的 `variable` 指向 CVariable |
| 可写变量 | 无新对象 | `modif_mode=1` **且** `modif_set_mode=1`，两个都要 |
| 一个字节拆成灯 | 无新对象 | `bit_mask` / `bit_shift` |
| 分组 | `CPrjItemBlock` | `parent_item` 与父块 `child_items` **互指** |
| 控制页 | 无新对象 | `CPrjDoc.html_control_page` 填外部 HTML 路径；页面用 `pcm` API |
| 记录仪 | —— | **必须改固件**（驱动 + TSA + RAM 缓冲），光改文件没用 |

三条经验：

1. **克隆优先**。对象图必须闭合（示波器→VarInfo→CVariable，Y 轴槽→YBlockInfo），从零手写必漏。
2. **改前完全退出 `pcmaster.exe`**，否则存盘覆盖。
3. **保留原始归档文本。** 从备份克隆对象块，按 `ObjId` 升序插到 `</objects>` 前，再更新全局变量表和父节点列表。XML 解析器只用于读取或校验，禁止整份回写。
4. 加完跑 `fm_watch.py verify`，检查对象位置、全局变量登记、父子互指、重复 ID、悬空引用和列表序号。

示波器结构、`pcm` 全部 API、控制页示例、Recorder 替代方案见 `references/features.md`；
对象字段表与校验代码见 `references/pmpx-structure.md`。
