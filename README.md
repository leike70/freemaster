# freemaster

给 AI 编码助手用的 **FreeMASTER 面板批量加变量**技能。不用打开 FreeMASTER 图形界面，一条命令把变量加进 `.pmpx` 工程，同时挂好四个地方，避免"脚本改了、面板永远是旧的"或"一片空白连列头都没有"。

适用于 STM32 这类用 FreeMASTER 做在线调试的嵌入式工程。

## 为什么不是手工改 XML

`.pmpx` 是 XML 归档，但一个变量要**同时**挂在四个位置，缺一个就出症状：

| 位置 | 作用 | 漏了会怎样 |
|---|---|---|
| `CPrjDoc.variables` | 全局变量表 | 面板里根本没这个变量 |
| `CPrjItemProject.watch_variables` | 根节点 watch 列表 | 不选文件夹时看不到 |
| `CPrjItemBlock(...).watch_variables` | 文件夹 watch 列表 | 选中该文件夹时看不到 |
| `CPrjItemBlock(...).variable_info` | 变量 → 行格式映射 | 行在、格式错 |
| `CPrjItemBlock(...).column_info` | 表格列定义 | **表格整片空白，连列头都没有** |

脚本把这些一次做完，还顺手校验对象引用完整性、ELF 路径和符号是否存在。

## 安装

技能目录直接拷到本地技能文件夹即可：

```bash
# DeepSeek Harness（DSH）
git clone https://github.com/leike70/freemaster.git ~/.dsh/skills/freemaster

# Claude Code
git clone https://github.com/leike70/freemaster.git ~/.claude/skills/freemaster
```

也可以完全不装，直接调脚本：

```bash
python ~/.dsh/skills/freemaster/scripts/fm_watch.py --help
```

依赖：Python 3.8+，**只用标准库**；校验符号时需要一个 `arm-none-eabi-nm`。

`arm-none-eabi-nm` 的查找顺序：`--nm` 参数 → `ARM_NM` 环境变量 → `PATH` → `D:\CODE\STM32CubeCLT*\...` → `C:\ST\...`。

## 用法

```bash
SKILL=~/.dsh/skills/freemaster

# 1) 看现状：文件夹、变量数、列数、ELF 路径是否有效
python $SKILL/scripts/fm_watch.py info -p 工程.pmpx

# 2) 加变量（文件夹不存在会自动建，并复制已有文件夹的列定义）
python $SKILL/scripts/fm_watch.py add -p 工程.pmpx --elf build/固件.elf --folder IMU \
    -v "g_imuPitchDeg:float:pitch角(度)" \
    -v "g_imuUpdateCount:u32:采样计数"

# 3) 校验：对象图、列表连续性、列定义、ELF 路径、符号
python $SKILL/scripts/fm_watch.py verify -p 工程.pmpx --elf build/固件.elf
```

变量写法 `符号[:类型[:描述]]`，类型支持 `float`（默认）/ `u32` / `s32` / `u16` / `s16` / `u8` / `s8`。
结构体成员写全路径，例如 `DartParaSet_DebugPara.Fire.BiasAngle`。

### 其它命令

| 命令 | 用途 |
|---|---|
| `add ... --no-root` | 只挂文件夹，不挂根节点 |
| `add ... --force` | 覆盖已有变量的类型/描述 |
| `remove -p X.pmpx -v 符号` | 只撤 watch 条目，保留变量定义 |
| `remove ... --purge` | 连变量定义一起删（**有风险**，可能连带删掉示波器/Recorder 配置） |
| `set-elf -p X.pmpx --elf X.elf` | 修正工程里的 ELF/MAP 路径 |
| `repair-columns -p X.pmpx --folder 名字` | 文件夹零列时补列 |

## 四条铁律（踩过才知道）

1. **改前完全退出 FreeMASTER（`pcmaster.exe`）。** 它只在启动时读工程，保存时把内存里的整份快照写回，脚本的修改会被覆盖。症状：脚本说改了，面板永远是旧的。
2. **先编译。** 固件带 `--gc-sections` 时，没被引用的全局变量不在 ELF 里。加进去不只是红色问号：`last_addr` 是旧的，面板会**按错地址读别的量**，显示的值和变量毫无关系。
3. **工程里的 ELF 路径必须指向当前 ELF。** 换构建目录或改工程名后，连接会弹 `Invalid ELF or MAP file name specified`。
4. **面板里不能有中文。** 变量描述、分组名、单位全用英文——中文会让 FreeMASTER 卡死。`add` 遇到中文描述直接报错，`verify` 会数出工程里还剩多少个中文字符。

## 症状对照

| 现象 | 原因 | 处理 |
|---|---|---|
| watch 表一片空白，连列头都没有 | 文件夹 `column_info` 是空数组 | `repair-columns` |
| 变量前红色问号，连接弹 `ELF Missing Symbol Definitions` | 符号不在 ELF（被 `--gc-sections` 删了，或 ELF 是旧的） | 重新编译；代码里留一次引用；不需要就 `remove` |
| 值明显不对、和变量无关 | 符号已不存在，面板按旧地址读了别的量 | 同上，用 `verify --elf` 找出来 |
| 变量加了，面板里看不到 | 选中的节点不对，或只挂了一处 | `info` 看各节点变量数 |
| 脚本改了，FreeMASTER 里还是旧的 | FreeMASTER 没退，保存时覆盖了文件 | 完全退出后重跑 |
| 有数但不刷新 | 没连接 / 采样周期 0 / 目标没 RUN | 看 GUI 连接状态和采样设置 |

## 还能做什么（不只加变量）

`.pmpx` 里所有功能都是对象树上的对象，加功能 = 克隆同类对象 + 换 `ObjId` + 挂引用。

| 能力 | 说明 | 状态 |
|---|---|---|
| 功能分组 | 树上的子块，每块有独立变量列表，点谁就只显示谁 | 已用 |
| 示波器 | 克隆 `CPrjItemScope` + VarInfo + YBlockInfo，指定信号、颜色、周期 | 实测可行 |
| 可写变量 | `modif_mode` 与 `modif_set_mode` 都置 1，缺一个写不进去 | 实测可行 |
| 字节拆位 | `bit_mask` 把状态字节拆成一排灯 | 字段已确认 |
| HTML 控制页 | 填 `html_control_page`，页面里用 `pcm` JS API 读写变量 | API 已核对 |
| 记录仪 | 光改文件没用，要固件带 FreeMASTER 驱动 + TSA 表 | 需改固件 |

示波器结构、`pcm` 全部 API、控制页示例、Recorder 的替代方案见
[`references/features.md`](references/features.md)。

两个坑先记住：

- **改前完全退出 `pcmaster.exe`**，否则存盘覆盖。
- 加完必跑校验：XML 可解析、`ObjId` 不重名、无悬空引用、`itemN` 从 0 连续。

## 写文件的安全性

- 写前自动备份 `工程.pmpx.bak-YYYYmmdd-HHMMSS`（同秒重名自动加序号）
- 先校验 XML、再原子替换
- 无变化时不写文件、不产生备份
- 检测到 `pcmaster.exe` 在运行就拒绝写入（`--force` 可跳过，不推荐）

## 目录

```
freemaster/
├── SKILL.md                  # 技能定义：流程、铁律、症状对照
├── references/
│   ├── pmpx-structure.md     # .pmpx 对象结构、字段表与校验细节
│   └── features.md           # 示波器 / 控制页 / 记录仪 / pcm API
└── scripts/
    └── fm_watch.py           # 命令行工具
```

## License

MIT
