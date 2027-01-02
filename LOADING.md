# 加载时机与 stub 设计(第三阶段子任务 A)

状态:**已集成构建,两轮静态审计修复已合并,未实机验证。** 下文逐项标注
[查证] / [推测] / [未验证]。stub 代码见 `src/stub.S`
(clang ARMv5TE Thumb 目标文件级组装通过,未链接、未运行)。

结论先行:

1. [查证] Xzonn 白金拼音模块不是新 overlay:它**复用 overlay 0**,
   放在 arena 划拨区 0x0226FFC0 起,靠 overlay 60 的静态初始化
   (sinit)钩子懒加载;loader 本体放在 arm9 零区 0x020F8834
   (上限 0x12C=300 字节)。
2. [未验证] overlay 60 到底是哪个应用、何时加载,本阶段没查清
   (见下)。因此**不能假设模块在标题/继续画面前已加载**;
   继续流程里确有会在起名界面之前调用 Get/SetValue 的路径。
3. 方案:入口跳板先到 arm9 内 stub(第三轮 200 字节,七选择子,
   clang 组装实测),
   stub 查全魔数、未加载则加载 overlay 0、失败/重入则回退原函数;
   本模块**并入拼音 overlay 0**(不分配新编号),stub 与 loader
   合并构建并删掉白金下无用的 LazyMain。构建 #4 实测
   loader+stub 非零范围 284/300 字节;第二轮估算约 292~300,
   构建时大小断言 <=0x12C 为准。

## 1. Xzonn 拼音 overlay 的加载方式 [查证]

来源:Xzonn/PokemonChineseTranslationRevise 浅克隆,仅文本阅读,
未运行其任何代码。

### 配置与编号

`asm/pinyin_keyboard/common/config.mk` 白金段:

- `OVERLAY_ID := 0`,`OVERLAY_ADDR := 0x0226FFC0`
- `OVERLAY_LDR_ADDR := 0x020F8834`
- `INJECT_OVERLAY_ID := 60`

即拼音模块占用 overlay 0 号,loader 注入点是 overlay 60 的
静态初始化。DP/HGSS 用的是另一条路(懒加载槽位
`NativeNameIn_LazyMain`,INJECT=-1),只有白金用 sinit 注入,
原因仓库里没有说明 [未验证]。

### loader 代码

`asm/pinyin_keyboard/overlay_ldr/src/overlay_ldr.c`,两个函数:

- `NativeNameIn_LazyMain`:DP/HGSS 的懒加载入口。白金构建时
  它仍被编译进 loader(`.text.loader_entry` 段排第一),
  但 `gen4_binaries.py` 白金分支不替换槽位,所以白金下是
  **死代码**,估算占 40~56 字节(见下节估算)。
- `LoadOverlay`:cookie(初值 0x50494E59,放在 .data)未清时
  调 `FS_LoadOverlay(0, OVERLAY_ID)` 并清 cookie;随后遍历
  `Orig_OverlayStaticInitBegin..End` 调用 overlay 60 原本的
  静态初始化函数。`OverlayStaticInitFunc` 是指向它的函数指针,
  构建时写进 overlay 表 60 号条目的 sinit 区间。

`FS_LoadOverlay` 签名见
`asm/pinyin_keyboard/common/lib/include/nitro/fs.h`:
`bool FS_LoadOverlay(u32 target, u32 id)`,target 为
MI_PROCESSOR_ARM9=0。日版白金地址 0x020C82F8
(`common/symbols_Pt.ld`,偶地址=ARM 代码,Thumb 调用需 BLX)。
overlay 60 原 sinit 区间为 0x02228224~0x02228228(同文件),
即原本只有一个静态初始化函数指针。

拼音 overlay 本体的初始化:`overlay/src/misc.S` 把
`OverlayInit` 放进 `.init_functions` 段,FS_LoadOverlay 加载
overlay 0 时运行它 → `NativeNameIn_Install()` 替换起名界面
的 Main/End 槽位。所以"加载 overlay 0"同时完成拼音安装,
重复加载会重跑 Install 并重置 overlay 的 .data/.bss
(见第 4 节双重加载风险)。

### arena 划拨(gen4_binaries.py install_keyboard)

[查证] `scripts/gen4_binaries.py`:

- `ARENA_LO["Pt"] = 0xC27AC`(arm9 内偏移,RAM 0x020C27AC)。
- 白金 loader 安装:目标偏移 0xF8834,强制
  `len(loader) <= 0x12C` 且目标区域原本全零,然后拷入 arm9。
  (DP 分支另有 autoload 区与 bss 检查,白金分支没有 bss 检查;
  loader 的 cookie 在 .data,注释明说为避免额外 BSS。)
- overlay 60 注入:把 overlay 表 `60*32+16` 处两个字改成
  `OverlayStaticInitFunc` 与其 +4,即 sinit 区间只含 loader
  的指针;原区间地址硬编码在 symbols_Pt.ld,LoadOverlay
  运行时再调用原函数。
- arena 划拨:校验 arm9 偏移 0xC27AC 处原值等于
  0x0226FFC0(overlay 地址),然后改写为
  `align16(0x0226FFC0 + __size__)`,`__size__` 含 .bss。
  即把主 arena 低水位上移,划拨区不再被堆分配。
- overlay 表 0 号条目改写:`+4` RAM 地址 0x0226FFC0、
  `+8` 文件长度(= `__ram_size__`,text+rodata+data+init)、
  `+12` bss 大小、`+16/+20` sinit 区间、`+28` 写 0;
  `+0` 文件 ID 不动,构建产出 `overlay_0000.bin` 替换原文件。
  原 overlay 0 的内容被整体覆盖——[推测] 原版 overlay 0 是
  空/占位条目(Xzonn 成品长期可用支持这一点),但本阶段
  没有核查 overarm9.bin 第 0 项原始值 [未验证]。

### loader 实际大小与零区剩余 [构建 #4 实测 + 估算]

构建 #4 产物零区非零范围 284 字节(loader 代码约 80 +
stub 196 + sinit 指针 4 + cookie 4)。第二轮 stub 192 字节,
loader cookie 三态逻辑增量在 clang 估算下约 +12~20 字节
(gcc 实际值以构建日志断言为准),合计估算约 292~300/300,
余量很小;若构建断言超限需再瘦身,不要放宽上限。
早期逐函数估算表保留如下供对照:

| 部分 | 估算字节 |
|---|---|
| NativeNameIn_LazyMain(白金死代码) | 40~56 |
| OverlayStaticInitFunc 指针 | 4 |
| LoadOverlay 本体+字面池 | 60~76 |
| loadCookie(.data)与对齐填充 | 4~12 |
| **合计** | **约 110~150** |

构建集成时以实际 `pt_overlay_ldr.bin` 大小断言
`loader + stub <= 0x12C`,不能靠估算。

## 2. 游戏启动时序与早期调用 [查证/推测]

来源:pret/pokeplatinum(美版)源码文本阅读。日版时序
[推测] 相同,未逐项核对日版二进制。

### 启动顺序

- `src/main.c` `NitroMain`:InitSystem → InitVRAM →
  InitApplication → Fonts 初始化 → `SaveData_Init()` →
  SoundSystem_Init → 正常启动时排队 game_opening 应用
  (overlay 77,文件 `src/game_opening/ov77_*.c`),
  错误重置时排队 game_start 的读档应用。
- `src/system.c` `InitSystem` 内 `FS_Init(1)` 并加载 FS 表,
  在 SaveData_Init 之前。即任何游戏代码调用被钩函数时,
  FS 已初始化,stub 里调 FS_LoadOverlay 原则上合法
  [推测,未实机]。
- `src/savedata.c` `SaveData_Init`:有存档时只做原始读取与
  校验;无存档时 `SaveData_Clear` → 各存档表 Init,其中
  `Party_Init`(src/party.c)对每只调 `Pokemon_Init`,
  而 `Pokemon_Init`(src/pokemon.c)只是清零+加密,
  **不经 Get/SetDataInternal**。即启动到开场动画之前,
  已查路径没有被钩调用。
- 标题画面 `src/applications/title_screen.c` 在 arm9
  (模板 overlayID = FS_OVERLAY_ID_NONE),只放 Giratina
  叫声(物种常量),全文未见 Pokemon/BoxPokemon Get/SetValue。
- 继续画面在主菜单 `src/main_menu/main_menu.c`(overlay 97):
  `RenderContinueOption` 只显示玩家名/时间/徽章/图鉴数
  (`sContinueOptionStringsIDs`),**不显示队伍**,未见
  Get/SetValue。但主菜单的其他入口(神秘礼物、GBA 迁移)
  必然读写宝可梦数据。
- 选"继续"后 `src/game_start.c` `GameStartLoadSave_Main`
  在系统/时钟不匹配时调 `Party_SetShayminLandForm`
  [推测] 内部对队伍逐只 Get/Set 物种与形态,经被钩函数。
  之后进 field,队伍菜单、状态页等大量调用。

### overlay 60 何时加载:未查清

- pret 源码里没有 overlay060 目录,60 号是命名 overlay
  之一,本阶段没能从 main.lsf(不在浅克隆范围内)确认其
  身份与加载时机。
- 两种可能都不能排除:(a) 它是起名相关应用,拼音在首次
  起名时才加载——那时继续/field 早已大量调用被钩函数;
  (b) 它是早期应用,标题前就加载——但 SaveData_Init 等
  更早路径仍在其前(已查路径无被钩调用,Fonts/Sound
  初始化未逐行查)。
- 结论:**加载时机不可依赖**,必须用 stub 兜底;overlay 60
  注入保留作第二触发点,谁先加载谁生效,另一方变为空操作
  (靠 cookie/state/魔数,见下)。

## 3. overlay 编号分配 [查证+建议]

- 沿用 Xzonn 做法:**本模块并入拼音 overlay 0**,链进同一个
  overlay ELF,排在拼音模块之后;`__size__`/`__ram_size__`/
  `__bss_size__` 与 arena-low 上移随之自动扩大
  (install_keyboard 已按符号计算)。模块约 7.3KB,
  arena 划拨总量 = 拼音 + 本模块,堆可用空间相应减少
  [未验证] 是否影响游戏堆峰值,需实机长流程回归。
- 不分配新编号:新编号需要新增 overlay 表条目与 ROM 文件
  ID,构建与打包改动大得多,且游戏自身的
  Overlay_LoadByID 记账(上限 8 个、重叠检查,
  src/game_overlay.c)不认识它,反而更危险。
- 模块首字放魔数 0x4E445350('NDSP'),stub 以此判断已加载。
  hooks.S 的 NameDisplay_CodeStart 目前是 `.word 0`,
  集成时改成魔数(本阶段未改 hooks.S)。
- 模块 .bss(sInHook 等)靠 FS_LoadOverlay 清零
  [推测] NitroSDK 标准行为,未实机;若模块需要显式初始化,
  往 overlay 的 `.init_functions` 加一项(现 linker 只收
  misc.o,需改 linker 脚本)。

## 4. stub 设计(src/stub.S)

入口跳板(0x02073E58 / 0x02074560 各 8 字节)改指
`NameDisplay_StubGet` / `NameDisplay_StubSet`,不再直跳模块。
stub 本体在 arm9 零区,与 loader 合并构建。

流程:

1. 保存 r0~r2 参数、选择子、r4、lr(共 24 字节,保持
   sp 8 字节对齐);r3 已被跳板占用,两原函数都不以 r3
   传参(ADDRESSES.md 已确认)。
2. state 半字(在 stub 镜像内回退偏移表后,初值 0):2=已
   加载,直接分发;1=加载中(重入,如中断/任务在加载期间
   调用),回退原函数;0=未加载,继续。
3. 调 `Pinyin_LoadOnce()`(见下),返回非零且模块首字魔数
   全 32 位匹配 → state=2,尾跳 C 钩子;否则 state 复位 0
   (下次调用重试),回退原函数。FS 重试次数由 loader cookie
   封顶(见下),stub 本身不锁存失败。
4. 回退路径:恢复参数与 lr,重放被跳板覆盖的入口指令,
   以 ldr/bx 尾跳原函数 entry+8(不用 BL/BLX:重放 push 已
   保存原 lr,尾声 pop pc 是唯一返回路径;旧版链接符号为
   偶地址时实际编码为 BLX,会切 ARM 状态进 Thumb 代码)。
   加载失败时退化为原版行为(显示日文名),不崩。预设名
   setter 回退则按原版存储,中文预设名会被原样存入(与
   现成汉化版相同);记录类钩子直跳 overlay,不经此回退,
   依赖模块已由主钩子加载,加载本身失败时该路径不安全
   (残留风险,见 AUDIT.md)。
5. 分发/回退统一出口:目标地址写入选择子栈槽,先用
   `ldr+mov` 恢复 lr(Thumb-1 的 pop 不能恢复 lr),
   再 pop 参数与 r4、跳过 lr 槽、`bx` 目标。r4 全程保存,
   符合 AAPCS;钩子/原函数以尾跳进入,返回直达调用者。

大小(clang `--target=armv5te-none-eabi -mthumb` 组装实测):

| 版本 | 字节 |
|---|---|
| 当前版(调 Pinyin_LoadOnce,七选择子+回退,分发魔数复查) | **200** |
| 构建 #4 实测 loader+stub 非零范围 | 284 / 300 |
| 第二轮估算 loader+stub | 约 292~300 / 300,构建断言为准 |

### Pinyin_LoadOnce:必须拆 loader [建议]

不能让 stub 直接调现有 `LoadOverlay`:它后半段遍历
Orig_OverlayStaticInitBegin/End,那两个指针指向 overlay 60
的 RAM,只在 overlay 60 已加载时有效;stub 首次触发时
overlay 60 多半未加载,调用即跳进垃圾内存。

也不能让 stub 绕过 cookie 直接 `FS_LoadOverlay(0,0)` 后
不管:之后 overlay 60 静态初始化会因 cookie 未清再加载
一次 overlay 0,重置本模块 .data/.bss 并重跑
NativeNameIn_Install(其 CaptureRetailTables 可能把已安装
的拼音表误捕为原表 [推测])。

因此集成时把 overlay_ldr.c 拆开:

- `Pinyin_LoadOnce()`:cookie 状态机 + FS_LoadOverlay(0,0),
  幂等,已加载返回 2(stub 直接存为 state),否则 0。cookie
  第三轮改小整数(免字面池比较,loader clang 估算 -16):
  2=未加载,1=加载中(FS 调用前置位,防 stub 与 overlay 60
  sinit 并发双重加载),0=已加载,3/4=已失败次数(失败恢复
  到该状态可重试),5=失败锁存不再尝试(防重试风暴,共三次
  FS 尝试)。原 sinit 区间日版恰一个函数指针,循环改单次
  调用。
  stub 与 overlay 60 包装都调它;包装在 LoadOnce 返回
  加载中/失败时仍遍历原 sinit(不依赖 overlay 0)。
- overlay 60 包装:调 Pinyin_LoadOnce 后再遍历原 sinit。
- 白金构建删掉 LazyMain(死代码,省 40~56 字节)。

若 loader 实在不能拆,备选是 stub 直调 FS 版:构建时导出
loadCookie 地址(ND_LOADER_COOKIE_ADDR),stub 加载成功后
清 cookie。注意该备选没有 cookie 状态机/失败封顶保护,
仅作历史备选记录,当前构建不使用。

### 重入与并发

- 加载期间的重入(state=1)回退原函数,不递归加载。
- stub 与 overlay 60 sinit 并发:先开始一方把 cookie 置 1,
  另一方 LoadOnce 返回 0 不再调 FS_LoadOverlay;stub 侧
  回退原函数且 state 复位 0,下次调用 cookie 已为 0 时
  正常分发。失败一方把 cookie 恢复为失败计数状态,重试上限
  3 次后锁存,此后 hooked 调用只回退不再读卡带。
- state 检查与置位之间被中断打断:靠 cookie 状态机与
  LoadOnce 幂等性收敛 [推测,未实机]。
- [未验证] 若首次被钩调用发生在游戏自己加载另一个
  overlay 的 sinit 内部,嵌套 FS_LoadOverlay 是否安全
  不知道。缓解:可选地再给 game_opening(overlay 77,
  启动后第一个应用)加同样的 sinit 注入,让模块在标题前
  就加载,把首次调用窗口压到最小;需要日版 overlay 77 的
  原 sinit 区间地址(查 overlay 表)。stub 仍保留兜底。
- 首次加载有一次卡带读取(拼音+本模块),可能造成一帧
  卡顿,预计发生在继续/进 field 时 [推测],可接受性
  需实机看。
- 软重置:arm9 镜像重载,state 与 cookie 复位,stub 会
  重新加载;overlay 0 区域残留的旧魔数不会误判,因为
  state=0 时仍走 LoadOnce+魔数复核。睡眠唤醒不卸载
  overlay,无影响 [推测]。
- 游戏自身从不卸载 overlay 0(它不在游戏的 overlay
  记账里)[推测];划拨区在 arena-low 之下,其他 overlay
  与堆都不会覆盖它。

## 5. 放不进零区时的替代 [建议]

按优先顺序:

1. 合并构建+删 LazyMain(当前方案,构建 #4 实测 284/300)。
2. stub 瘦身:去掉回退重放路径(失败即崩,约省 40 字节,
   stub 约 112 字节)——不推荐,失去安全退化。
3. 更早注入点单独使用(overlay 77 sinit 或 NitroMain
   入口钩,需定位日版地址):省 stub,但首次调用窗口与
   嵌套加载风险仍在,且改动面更大。只建议作 stub 的
   补充,不作替代。
4. arm9 其他零区:第二阶段已查最长零填充就是这 300 字节,
   其余是数据表零字段,不可用 [查证,见 ADDRESSES.md]。

## 6. 未验证清单

- overlay 60 的身份与加载时机;原 overlay 0 条目原始值。
- loader 实际编译大小(需 devkitARM 构建后断言)。
- FS_LoadOverlay 在首次被钩调用上下文(继续/field/战斗
  等)是否安全,包括嵌套 overlay 加载、栈深度、缓存一致性
  (魔数读取与代码执行)。
- 双重加载防护(cookie/state/魔数)在实机上的实际顺序:
  overlay 60 先加载 vs stub 先加载,两种都要测。
- arena 再划拨 7.3KB 后游戏堆峰值与长流程稳定性。
- 全部实机行为(melonDS,先备份存档):冷启动→标题→继续→
  field 首帧、神秘礼物/GBA 迁移入口、新游戏起名、
  软重置后再次继续、睡眠唤醒。

## 附:证据索引

- Xzonn:`asm/pinyin_keyboard/common/config.mk`(白金段)、
  `overlay_ldr/src/overlay_ldr.c`(LoadOverlay/LazyMain)、
  `overlay/src/misc.S`+`overlay_entry.c`(OverlayInit)、
  `common/symbols_Pt.ld`(FS_LoadOverlay 0x020C82F8、
  原 sinit 0x02228224~28)、
  `common/lib/include/nitro/fs.h`(FS_LoadOverlay 签名)、
  `scripts/gen4_binaries.py` install_keyboard
  (ARENA_LO Pt=0xC27AC、loader ≤0x12C 且目标全零、
  overlay 表 60 号 sinit 改写、arena-low 上移、
  overlay 表 0 号改写)。
- pret/pokeplatinum:`src/main.c` NitroMain、
  `src/system.c` InitSystem(FS_Init)、
  `src/savedata.c` SaveData_Init、
  `src/party.c` Party_Init、`src/pokemon.c` Pokemon_Init、
  `src/applications/title_screen.c`(arm9 标题画面)、
  `src/main_menu/main_menu.c` RenderContinueOption、
  `src/game_start.c` GameStartLoadSave_Main、
  `src/game_overlay.c` Overlay_LoadByID、
  `src/overlay_manager.c` ApplicationManager_Exec。
- 本项目:ADDRESSES.md(钩子地址、入口字节、零区结论)、
  DESIGN.md(模块体积与风险)、src/hooks.S(跳板与重放)、
  src/stub.S(本阶段新增)。

## 第三轮补充(2027-01-02)

- 首次加载预期点修正:主菜单继续画面渲染调
  StringTemplate_SetPlayerName(pret RenderContinueOption),
  即选择子 5 在主菜单就触发加载,早于继续后日志自动显示/
  电视/名人堂;新档起名 setter 同理。日志在线事件解包
  (0x0202BFF4)仍改走 stub 选择子 6 兜底,因为日志自动
  显示本身早于地图载入与任何队伍读取。
- stub 每次分发复查全魔数(state=2 不再盲信),失配回退
  原版行为;state 改字节。软重置 OS_ResetSystem 全重载
  arm9,cookie/state 同步复位;睡眠 RAM 保持。详见
  AUDIT.md 第三轮加载节。
