# 面板功能：示波器 / 控制页 / 记录仪

变量是面板的地基，其余功能都是在对象树上加另一类对象。本文件记**怎么加**、字段叫**什么**、哪些已经实测。

标记约定：

- **【实测】** 本机工程上真跑过，FreeMASTER 打开确认。
- **【推断】** 结构出自真实文件，但语义是推的，没单独验证。
- **【未知】** 没有样本，别照抄。

## 1. 树节点有三种

| 类型 | 是什么 | 独有成员 |
|---|---|---|
| `CPrjItemProject` | 根节点 | 与块相同 |
| `CPrjItemBlock` | 普通文件夹 | 与根相同 |
| `CPrjItemScope` | **示波器项** | `scope_period`、`varN_info`、`yblockN_info`、`graph_*` |

三种都带同一套公共成员，改哪个都逃不掉：

```xml
<member name="parent_item" type="CObject_ptr">ObjId0041</member>
<member name="name" type="string">文件夹名</member>
<member name="watch_variables" type="CObListEx">ObjId0046</member>
<member name="child_items" type="CObList">ObjId0048</member>
<member name="column_info" type="CObArrayEx">ObjId0050</member>
<member name="variable_info" type="CMapObToObEx">ObjId0057</member>
<member name="cell_format" type="CPrjItemBlock_CellFormat">ObjId0049</member>
<member name="ena_inplace_values" type="sint32">1</member>
```

`parent_item` 和父节点的 `child_items` **必须互相指向**，只改一边会掉节点或悬空。

## 2. 通用六步（加任何功能都走这套）

1. 找父节点：要挂在谁下面，就读它的 `child_items` / `watch_variables`。
2. **克隆同类型对象**：从现有对象整段复制。不要从零手写——闭包关系（引用哪些子对象、子对象又有哪些字段）都在样本里。
3. 分配 `ObjId`：取全文件最大编号 +1，**全局唯一**。
4. 改字段：名字、引用、参数。
5. 挂引用：父列表追加 `itemN`，编号从 0 连续。
6. 校验：XML 可解析、对象不重名、无悬空引用、列表项连续。

克隆比构造安全，是因为 FreeMASTER 的对象图**必须闭合**：示波器引用 VarInfo，VarInfo 引用 CVariable，Y 轴槽引用 YBlockInfo，少一环就打不开工程。

## 3. 示波器 【实测】

一个 `CPrjItemScope` 自带整套配置：

```xml
<object name="ObjId0292" type="CPrjItemScope">
  <member name="parent_item" type="CObject_ptr">ObjId0288</member>
  <member name="name" type="string">Force</member>
  <member name="graph_buffer" type="sint32">10000</member>       <!-- 缓冲点数 -->
  <member name="graph_type" type="sint32">0</member>
  <member name="graph_x_units" type="sint32">2</member>          <!-- 时间轴单位 -->
  <member name="graph_x_label" type="string">Time</member>
  <member name="graph_grid_horz" type="sint32">1</member>
  <member name="graph_grid_vert" type="sint32">1</member>
  <member name="graph_legend_loc" type="sint32">0</member>
  <member name="graph_var_count" type="sint32">2</member>
  <member name="var_count" type="sint32">2</member>
  <member name="var0_info" type="CPrjItemRS_VarInfo">ObjId0293</member>
  <member name="var1_info" type="CPrjItemRS_VarInfo">ObjId0294</member>
  <member name="yblock0_info" type="CPrjItemRS_YBlockInfo">ObjId0295</member>
  <!-- yblock1..5 同样，必须 6 个 -->
  <member name="scope_period" type="real64">2.00000000000000004163e-02</member>  <!-- 采样周期，秒 -->
  <member name="scope_x_autoscale" type="sint32">1</member>
  <member name="scope_x_width" type="real64">1.00000000000000000000e+01</member>
</object>
```

信号槽 `CPrjItemRS_VarInfo`（一个变量一个）：

```xml
<object name="ObjId0293" type="CPrjItemRS_VarInfo">
  <member name="variable" type="CObject_ptr">ObjId0286</member>  <!-- 指向 CVariable -->
  <member name="visible" type="sint32">1</member>
  <member name="y_block" type="sint32">0</member>                 <!-- 用第几组 Y 轴 -->
  <member name="color" type="uint32">0x478C00</member>           <!-- 0xRRGGBB -->
</object>
```

Y 轴 `CPrjItemRS_YBlockInfo`（左右双轴 + 范围）：

```xml
<member name="laxis_label" type="string">lAxis</member>
<member name="laxis_min" type="real64">-1.0e+01</member>
<member name="laxis_min_auto" type="sint32">1</member>
<member name="raxis_label" type="string">rAxis</member>
<member name="raxis_min_auto" type="sint32">1</member>
<member name="join_class" type="sint32">0</member>
```

**克隆步骤**：

1. 复制一个现成 `CPrjItemScope` 整段（连同 6 个 YBlockInfo、N 个 VarInfo）。
2. `parent_item` 改成目标块，目标块的 `child_items` 追加它。
3. `var0_info` 的 `variable` 改成目标 `CVariable`，`color` 换色。
4. 6 个 YBlock 全克隆（引用槽是固定的 6 个，少一个可能不认）。
5. 参数量级：`scope_period` 是**秒**（0.02 = 50 Hz）；`graph_buffer` 是点数。
6. 加完后确认 `graph_var_count` / `var_count` 等于实际信号数。

**上限**：示波器是 PC 端轮询，采样率受通信带宽。多台同时开、每条线多，都会卡。

**触发**：对象里**没有** `trig_*` 字段（本机样本查过）。要么不存在，要么存在别处——【未知】，别承诺。

## 4. 变量显示增强（只改字段，不加对象）

| 想要 | 改哪里 |
|---|---|
| 能写 | `CVariable.modif_mode=1` 且 `modif_set_mode=1`（两个都要） |
| 写入范围/步进 | `modif_set_min` / `modif_set_max` / `modif_set_step`，都是字符串 |
| 一个字节拆成 8 个位 | `bit_mask`（默认 `no mask (-1)`）+ `bit_shift`；想看某位就复制变量改 mask |
| 十进制/十六进制/浮点 | `treat_as`（0 无符号 / 1 有符号 / 2 浮点）+ `type_fmt` + `show_as` |
| 单位 | `unit` |
| 刷新周期 | `period`，单位 ms；**0 = 不自动刷新**（表现为“有数但不更新”） |
| 枚举显示 | 变量 `enum_enabled=1` + `enum` 指向枚举名，枚举表挂在 `CPrjDoc.enum_db_man`（`CEnumList.enums_list`）【推断】 |
| 数值换算 | `value_trf` 【未知】：本机 124 个变量全是 `NULL`，没有样本；要做得先在 GUI 里配一个再照抄 |
| 自动存 CSV | 树节点的 `data_capture_mode` / `data_capture_dir` / `data_capture_file_type` |

**写变量的陷阱**：固件里“写了立刻消费”的触发量（`if (req==1) { 干活(); req=0; }`），在面板上看起来像“写不进去”。验证方式不是看原变量，而是看一个只增不减的计数器。

## 5. 控制页 【实测字段，页面本身未跑】

`.pmpx` 里只有两个相关字段，都在 `CPrjDoc`：

```xml
<member name="html_control_page" type="string"/>        <!-- 填空 = 没有控制页 -->
<member name="html_rendering_engine" type="sint32">2</member>   <!-- Chromium -->
```

页面是**外部 HTML 文件**（本地路径或 URL），不在工程文件里。效果：定义后**所有树节点**都能随时切到这页，相当于一块常驻仪表盘。

页面里可用注入的 `pcm` 对象，本机 API 源码在 `C:\NXP\FreeMASTER 3.2\FreeMASTER\html\freemaster-client.js`。

**变量**

```
pcm.ReadVariable(name) / pcm.WriteVariable(name, value)
pcm.ReadIntVariable / WriteIntVariable / ReadFloatVariable / WriteFloatVariable
pcm.ReadMultipleVariables([...]) / WriteMultipleVariables([...])
pcm.ReadIntArray / WriteIntArray（同理 UInt/Double/Float）
pcm.SubscribeVariable(name, cb) / UnSubscribeVariable     ← 值变回调，不用轮询
```

**内存与符号**

```
pcm.ReadMemory / WriteMemory          任意地址读写
pcm.DefineSymbol / ReadELF / EnumSymbols
pcm.DefineVariable({...}) / DeleteVariable / DeleteAllScriptVariables
```

**采集与刺激**

```
pcm.DefineOscilloscope / SetupOscilloscope / GetOscilloscopeData
pcm.SetupRecorder / StartRecorder / StopRecorder / GetRecorderData
pcm.DefineStimulator / RunStimulators / StopStimulators
```

**工程与通信**

```
pcm.StartComm / StopComm / StartStopComm / IsCommPortOpen
pcm.OpenProject / SaveProject / GetProjectOptions / SetProjectOptions
pcm.SendCommand(...)                  发应用命令给目标
pcm.EnableEvents / FireCustomEvent / DispatchEvent
```

**最小示例**（进页先连，读到值再上屏）：

```html
<script>
async function go() {
  if (!pcm.IsCommPortOpen()) await pcm.StartComm();
  const v = await pcm.ReadVariable("g_levelMotorOnlineMask");
  document.getElementById("mask").textContent = v;
}
</script>
```

注意：控制页和变量表是同一套通信，**采样率一样受限**，别指望用它抓 1 ms 的尖峰。

## 6. 记录仪 Recorder 【未知】

和示波器的本质区别：**记录仪在目标板内存里采样，按 CPU 速度**；示波器是 PC 轮询。

代价：固件里必须有 FreeMASTER 通信驱动 + TSA 变量表，再加一块 RAM 缓冲、周期调用 `FMSTR_Poll()`。
`C:\NXP\FreeMASTER 3.2\FreeMASTER\` 只装了 GUI，**不带驱动源码**，要用得从 NXP 的 `nxp-mcuxpresso/freemaster` 取。

工程文件里的对象类型本机没有样本（工程里没有 Recorder），**别凭空构造**。JSON-RPC 侧参数供参考：

```
rec_id / rec_time_base / rec_total_samples / trig_pretrigger
```

**替代方案（推荐先做）**：固件里自己开环形缓冲，面板按绝对地址读。

```c
volatile int16_t buf[4][1000];
volatile uint32_t head;
```

1 kHz 写一次不费劲，不用驱动、不用改通信；缺点是没有真正的触发逻辑，下载要几千次读。

## 7. FreeMASTER 3.2 新增对象

1. 从能正常打开的备份中用正则提取同类型对象块，修改对象的 `name`（即 `ObjId`）和成员字段。将本批对象按编号升序拼到 `</objects>` 之前，保留原有文本和行尾。禁止用 XML 库整体回写。对 `<xmlarchive>` 调用 `root.append()` 会把对象放在 `</objects>` 之后，XML 依然能解析，FreeMASTER 却可能打不开工程。
2. 沿 `CPrjDoc.variables` 找到全局变量表（`CObList`）。每个新 `CVariable` 都要在表尾追加一条 `itemN` 引用，序号从已有条目接着排。
3. 用示波器的 `parent_item` 指向目标父块，再沿父块的 `child_items` 找到列表并追加示波器 ID，使两边互指。

同一次加 4 个变量和 1 个示波器时，已有示例共新增 15 个对象。该工程的全局变量表是 `ObjId0003`，新变量占 `item130` 至 `item133`；父块的子项表是 `ObjId0739`，示波器占 `item1`。其他工程按引用和现有序号定位。

## 8. 改完的校验清单

1. 运行 `fm_watch.py verify`，检查 XML、对象是否直接位于 `<objects>` 内、变量是否登记进全局表、父子引用是否一致、对象 ID 是否重复或悬空，以及列表和映射序号是否连续。
2. 手动检查本批对象按编号升序排列，相关数组的 `indexN` 从 0 连续。
3. 完全退出 `pcmaster.exe` 后重新打开工程，确认示波器节点和图表可见。连接设备后确认曲线有数据。
