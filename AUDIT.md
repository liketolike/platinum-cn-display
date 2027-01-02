# 补丁实际改动清单与验收审计(静态)

对照 DESIGN.md 改动点清单逐项核对。构建在 GitHub Actions 上跑,
本审计为静态核对;字节级 diff 由构建日志的 [name-display] 行与
tools/verify_patch.py 输出提供,构建后需人工核对日志。
全部游戏内行为未实机验证,见 TESTING.md。

## 改动清单

文本(构建时):
- 408 物种名:中文(与 Xzonn 现成版一致,供显示)。
- 421 预设名:中文(选择列表显示)。
- 369 游戏内交换预设昵称:保持日文原文(与现成版不同)。
- 其余文本/字库/图片:与 Xzonn 现成版一致,未动。

代码(overlay 0 内新增模块,约 10-12KB:产物模块 text 2828 +
日文名表 5952 + 预设名表 1536 + data/bss;clang 对象估算
11.8KB):
- name_display.c 主读/写钩子与记录转换辅助、record_hooks.c
  记录转换、trainer_name.c 预设名转换、hooks.S 魔数+钩子
  分发表+重放+序言、jp_species_names.h 日文名表、
  preset_names.h 预设名表、replay_gen.S 构建时生成的三处
  记录重放桩(段与字面池均 4 对齐)。
- arena-low 随 overlay 体积自动上移(现有 install_keyboard
  机制);构建 #5 划拨总量 0x76D0(30.4KB,拼音+本模块),
  本模块增量约 11KB。堆峰值估算见第三轮加载节,未实机测。

arm9 字节改动(全部带原字节/原目标校验,失败中止构建):
- 0x02073E58、0x02074560:8 字节跳板 -> 加载 stub 选择子 0/1。
- 0x02027420、0x0202742C、0x02025A94、0x0200B3D4:8 字节
  跳板 -> 加载 stub 选择子 2/3/4/5(劲敌 getter/setter、
  主角 setter、主角对话;不直跳 overlay)。
- 0x0202DD9C、0x0202BCC4、0x0202BD94:12 字节跳板 -> 记录
  序言(原 12 字节已校验;直跳 overlay,见残留风险)。
- BL 调用点改写 5 处:0x0205256C、0x0204A734、0x02029568、
  0x02029F92、0x0206CEF0 -> 记录包装函数
  (原目标校验;直跳 overlay,同残留风险)。
- BL 调用点 0x0202BFF4(冒险记录在线事件解包)-> 加载 stub
  选择子 6(原目标校验;不直跳 overlay,见第三轮加载节)。
- 0x020EF67C:TV 节目表指针 -> 显示包装函数(原值校验)。
- 0x020F8834 零区:loader(拆 LoadOnce、删白金死代码)+ stub
  (第三轮 stub 200 字节,clang 组装实测;loader+stub 构建
  断言 <=0x12C,构建 #5 实测非零范围 296/300,第三轮
  loader 瘦身 clang 估算 -16、stub +8,净估算约 288/300,
  gcc 实际以构建断言为准)。
  stub 每次分发全 32 位魔数复查,钩子分发表在 overlay
  魔数之后;
  无 nd_addrs.h 时组装直接报错,占位地址不能出货。
- overlay 表 0 号/60 号、arena-low:沿用 Xzonn 现有改写,
  数值随模块体积变化。

未改动确认(静态):
- 存档格式:未改任何存档结构定义;写入存档的名字字段只经
  写钩子/记录转换,目标是与日文原版逐字节一致(名字字段
  终止符后全填 0xFFFF,不写栈残留)。
- 物种数据/种族值/招式数据:未动。
- 宝可梦结构体、加密/校验:未动;钩子在解密后数据上工作。
- TrainerInfo_Name 读取入口未钩,无中文名入库路径;盒子名、
  邮件、简易会话未动(中文输入仍乱码,已在 README/TESTING
  提醒)。

已知遗漏(设计如此,已写入 README/TESTING):
- 训练家卡、继续画面、战斗开场、状态页 OT 名显示日文。
- 名人堂 OT 名、换装相册/电视训练家名、冒险记录玩家名
  等已拷进记录的训练家名显示日文。
- 游戏内交换预设昵称显示日文;旧中文记录无法追溯修复。
- 真昵称恰等于物种名/蛋名时记录边界按无昵称处理(存档
  仍日文);外文真昵称经记录恢复可能显示中文物种名。

## 2027-01-02 验收审计合并修复

- B1 hooks.S/replay_gen.S 重放段、序言段、字面池加 .align 2;
  verify 断言魔数 4 对齐。
- H1 记录转换 CopyName 全字段填终止符,五处记录不再写栈垃圾。
- H2 预设名 setter 两处+主角对话改走 loading stub 选择子
  3/4/5,回退重实现/重放入口字节;只选预设名不用拼音也安全。
- H3 名人堂等记录带蛋:中文蛋名存日文タマゴ,旧日文蛋名
  显示中文蛋名(物种已知/未知两条转换路径)。
- I1 写钩子先物种范围检查后查文本库。I2 蛋名转换仅限蛋
  路径,真昵称"蛋/タマゴ"原样保留。I3 写空昵称回退物种名
  行为,外文无昵称宠不误置 hasNickname。I4 全部名字比较
  有界、缓冲区强制终止符。I5 stub 全魔数比较,占位地址
  组装报错,gen_stub_addrs 校验符号与地址范围。
- I6 记录序言/调用点直跳 overlay:零区放不下三处回退重放,
  改为路径证明+校验保护——调用者(PC 名人堂、交换房间、
  GTS、电视、对战塔、相册)均在游戏内、队伍/盒子数据已
  经主读钩子读取之后才可达,主钩子已先加载模块;integrate
  校验三处入口原字节,verify 校验跳板目标。残留风险:若
  模块加载本身失败,记录路径仍不安全(正常游玩不预期)。
- I7 电视显示指针加强检查:对齐、段末端在主内存、物种
  范围、昵称终止符,任一失败不改写内存。
- I8 冒险记录 FriendTrade(类型 9):pret 源码无创建函数,
  仅存/读/打印分发;创建侧只有交换/GTS 两处且已钩,类型 9
  显示经 GetOnlineEventTrade 钩子覆盖。证据见 record_hooks.c。
- I9 verify 加强:跳板目标范围/奇偶/互异、魔数对齐与唯一、
  分发表六目标、stub 魔数池字、文本 408/421 条目数断言;
  integrate 三处记录跳板原字节校验。

## 本地已验证

- integrate.py 锚点 dry-run:全部锚点在 Xzonn 固定 commit
  54a3ab6 上恰好命中一次。
- 全部源码 clang ARMv5TE Thumb 编译零警告;stub 192 字节,
  链接到零区地址后回退 BL 目标逐一核对。
- mock 模拟关键路径:蛋记录中日互转、真昵称蛋名、空昵称、
  物种越界、记录字段填充、预设名回退逻辑。
- repo/ 内无 ROM/原始二进制文件(已查);README 英文且无
  PKHeX 字样。

## 未验证(需 Actions 构建 + K 实机)

- Actions 构建 #5 全流程、loader+stub 实际大小(估算约
  292~300/300,构建断言为准)、静态校验输出。
- 全部游戏内行为,见 TESTING.md。静态验证不等于实机可用。

## 2027-01-02 第二轮审计合并修复

- P0 hooks.S 记录序言销毁 r3 活参数:换审计验证序列,汇编
  验证 r0-r3/lr/sp/r4 全恢复;verify 查序言指令模式 x3。
- P1 stub 回退 BL/BLX 改 ldr/bx(+12),瘦身 -16,stub 192
  字节;verify 查池字与零区无 BL/BLX 指向 entry+8。
- P1 loader cookie 三态(魔数/1/0)+失败计数魔数+3 锁存,
  防双重加载与重试风暴;stub state 一致性见 DESIGN/LOADING。
- R1-R13 写/读钩子与记录转换全项修复,见 DESIGN 第二轮节;
  pret 顺序证据写入 name_display.c 头注释。
- 构建链 H1-H6/M1/M4/M5/M7/M8:精确符号比对、黄金哈希、
  生成断言+CI 重生成 diff、metadata commit、文件清单/CRC/
  overlay 表、TESTING 盲区、已知遗漏补全、LICENSE 引用。
- 本地验证:clang ARMv5TE -Wall -Wextra -Werror 零警告;
  mock 模拟 54 项关键分支全过;integrate dry-run 锚点全中;
  名表重生成与仓库文件逐字节一致;verify 对构建 #4 产物
  报出 6 项旧问题(metadata 无 commit、旧序言、回退池字缺失
  x3、BL/BLX 回退尾),其余检查通过。
- 残留见 DESIGN 第二轮节末。静态验证不等于实机可用。

## 2027-01-02 构建 #5 实机故障根因与修复

- 症状:现有存档打开黑屏;新档起名后人物冻结。首次实机验证。
- 根因(产物字节实证):integrate.py 的 SYMBOLS_Pt_EXTRA 把 11 个
  Thumb 游戏函数定义为偶地址,GNU ld 按绝对符号奇偶决定
  BL/BLX(奇=Thumb 编码 BL,偶=ARM 编码 BLX-immediate),模块
  全部 17 处对外调用编码为 BLX,跳入 Thumb 游戏代码时切 ARM
  状态执行必然崩。对照同产物内:拼音导入在 symbols_Pt.ld 中
  定义为 addr|1,10 处调用全为 BL;偶地址的 FS_LoadOverlay
  (ARM 代码)在 loader 中正确编码为 BLX。加载/stub/overlay
  表/arena 逐字节核对无误,不是加载时机问题。
- 修复方向更正(第三轮深查):初版修复误把方向写反(改偶地址
  并声称与 Xzonn 一致,实际 Xzonn 是 addr|1),构建 #6 若按此
  构建仍为 17 处 BLX、被 verify 的 BLX 门在 CI 拦下。现已改回
  addr|1(integrate/verify/gen_stub_addrs 三处门同步翻转并写明
  对照证据);verify 对构建 #5 产物恰好报 17 处 BLX。
- 残留:修复后仍未实机;加载上下文、记录直跳等残留风险不变,
  按 TESTING.md 用存档副本验收。

## 2027-01-02 第三轮深查:产物字节级全模块反汇编

构建 #5 产物(6368374 字节,sha256 dcbb1c9e...)ndspy 解包 +
capstone 递归下降反汇编本模块全部代码:模块 text
0x02270730..0x0227123C 共 2828 字节、1214 条指令(1120 条
2 字节 + 94 条 BL/BLX),入口为分发 6 + 序言 3 + 记录包装
5 类 + TV 指针,内部 BL 77 处全为 Thumb overlay 内目标,
对外调用 17 处全为上述 BLX(10 个导入,CharCode_Compare
未被调用),bx 仅 8 处(重放 2 + 序言 3 + 记录重放 3,池字
均为目标|1)。覆盖完整:未达字节仅 nop 对齐与魔数/分发表。
逐函数核对:序言/尾声寄存器保存恢复、push+sub 栈 8 对齐
(有调用的函数全满足)、参数传递、物种范围(1..495)、
字面池(日文名表 0x022713B8、蛋/坏蛋名表尾、预设名表
0x02272AF8、.data 缓存标记 0x02277568/6C 初值 -1、.bss
缓存名/深度/备忘 0x02277654..88)均正确;无跳转表、无
PC 写、无 ARMv6 指令、无 libc 调用。分发表顺序与 stub
选择子 0..5、回退偏移表顺序三方一致;记录跳板→序言→
包装→重放链、6 处调用点 BL、TV 指针目标全对。零区
loader+stub 非零范围 296/300,cookie 三态/失败封顶
(magic+2 比较、>=magic+3 锁存)、state、回退重放块逐字节
正确。overlay 表 0 号 size=文件长 0x75B4、bss 0x114、
sinit 单指针指向 overlay 首 ARM veneer(b -> ldr pc ->
OverlayInit|1,偶地址非 bug);arena-low 0x02277690 =
align16(ram+size+bss),verify 新增此门。overlay 16 末端
恰为 overlay 0 起始,无重叠。文本 369/408/421 门全过。
除 BLX 方向外未发现新的代码级问题。静态验证不等于实机
可用,修复后仍需按 TESTING.md 用存档副本验收。

## 2027-01-02 第三轮深查:残留清单+加载机制

逐项结论(证据:pret/pokeplatinum 与 Xzonn 克隆纯文本阅读,
未运行其代码;本仓库源码 clang 编译+状态机模拟):

- 首次加载 FS 上下文:预期首次被钩调用在主菜单继续画面渲染
  (pret RenderContinueOption 调 StringTemplate_SetPlayerName,
  选择子 5)或新档起名(setter 选择子 3/4),主线程、无 FS
  操作在飞;overlay 60 包装在原 Xzonn 设计中本就在另一
  overlay 的 sinit 阶段嵌套 FS_LoadOverlay。pret IRQ/VBlank
  任务(图形动画)不调被钩函数,中断上下文首次加载不预期,
  state=1 重入回退兜底。FS 异步加载在飞时重试的理论窗口
  由 cookie 三次封顶压缩。未实机。
- 记录类直跳:发现一处可达性证明不成立——冒险记录在线
  事件解包(0x0202BFF4)在继续时日志自动显示
  (FieldTask_LoadSavedGameMap 在载入地图前开日志)即可达,
  早于任何队伍/盒子读取。已修复:该 BL 改指 stub 选择子 6,
  分发表加第 7 项,回退为原函数尾跳(签名一致、r3 未用)。
  其余 9 处(3 入口跳板+5 BL+TV 指针)靠主菜单继续渲染已
  加载模块+游戏内队伍读取证明;零区放不下全部回退
  (TV/名人堂等每处约 14 字节起,名人堂 r3 活参数更贵),
  加载失败锁存时仍可能崩——残留,正常游玩不预期。
- stub state=2 不复查魔数:已修复,魔数检查移到分发路径,
  每次分发全 32 位复查,失配复位 state 并回退原版行为;
  state 改字节(表+7),回退表 7 项。LoadOnce 改返回 2
  (stub 直接存为 state),cookie 改小整数 2/1/0/3/4/5
  (原魔数 cookie 需字面池比较),原 sinit 单指针循环改
  单次调用(日版区间恰一个函数指针),loader clang 估算
  -16 字节抵消 stub +8。状态机模拟 8 场景全过。
- 主角对话 scratch 偏移 0xC:日版入口字节反汇编即
  ldr r0,[r5,#0xc]/ldr r2,[r5,#0xc](ADDRESSES.md),pret
  结构体 templateBuf 同在 +0xC,双证据;另加 scratch 空
  指针守卫。
- 电视 TryGet 不清 dst:逐调用者分析(2 处直写存档结构
  残留旧真昵称、1 处清零结构、2 处未初始化栈结构为原版
  bug);该路径只在有真昵称时拷存档昵称原文,读钩子原样
  返回,永不引入中文编码物种名,残留字段 hasNickname=0
  时为死字段。不加钩子(日版地址未核实/需 5 处直跳),
  注释已写入 record_hooks.c。
- arena 堆峰值估算:划拨总量 30.4KB,本模块增量约 11KB;
  pret 堆 SYSTEM 0xD200+SAVE 0x20E00+APPLICATION
  0x10D800=0x13BC00,自原 arena-low 0x0226FFC0 起至
  约 0x023ABBC0,距主内存 arena 顶(约 0x023E0000,假设)
  原版余量约 214KB,划拨后约 184KB,增量占比小;固定地址
  overlay 均结束于原 arena-low 之下(US 版最高对象
  0x0226CE54),不会覆盖划拨区。峰值未实机测。
- 拼音 Install 共存/提前加载:Install 写 arm9 静态槽位
  0x020F2440/44、读 arm9 表 0x02100048,NativePinyin_Init
  无 FS/堆分配,提前到主菜单触发安全;双重加载防护
  (cookie)仍是拼音表捕获正确性的承重墙。overlay 60 按
  US lsf 顺序为 http overlay,日版编号未核实,不依赖。
- 软重置/睡眠:软重置走 OS_ResetSystem 全重载 arm9,
  cookie/state 同步复位,overlay 区旧魔数因 state=0 仍走
  LoadOnce+魔数复核;睡眠 RAM 保持、无卸载。模拟器存档
  状态(state)一致性不在保证内。
- 本地验证:全部 C/汇编 clang ARMv5TE -Wall -Wextra
  -Werror 零警告(stub 200 字节,DIRECT_FS 变体亦组装
  通过);integrate/verify/gen_stub_addrs/mutation harness
  同步 7 选择子;py_compile 通过。未推送、未实机,不声称
  实机可用。

## 构建 #7 失败:gen_stub_addrs 未定义符号门误报 _start

- 现象:build-font 成功,build-patch 在 Generate stub addresses
  from overlay ELF 步失败,后续跳过,无产物(run 53258178827,
  commit ae7d365)。
- 根因:本轮新增 --symbols-ld 未定义符号门要求 overlay ELF
  全部未定义符号都在 symbols_Pt.ld 中定义;但 Xzonn overlay 与
  loader 的 linker.ld 均写 ENTRY(_start) 且无人定义 _start,
  GNU ld 容忍未定义入口符号,两个 ELF 都带未定义 _start。
  游戏按固定地址加载二进制并直调钩子入口,ELF 入口点永不使用。
  路径 xzonn/asm/pinyin_keyboard/common/symbols_Pt.ld 在固定
  commit 存在,parse_symbols_ld 对 addr|1 解析正确,奇偶门无误;
  纯属白名单漏了 ENTRY 占位符。
- 修复:verify_patch.py 新增 ELF_UNDEFINED_OK={"_start"} 单名
  白名单,gen_stub_addrs.py 与 verify 的 overlay/loader 两处
  未定义门共用;其他未定义符号仍拦截。mutation harness 新增
  _start 单独放行、_start+真缺失符号仍拦截三例。
- 本地验证:合成 overlay ELF(钩子/序言/包装/魔数分发表/
  addr|1 导入/_start 未定义)跑 gen_stub_addrs 全参通过;
  旧门逻辑对同一 ELF 报 undefined=['_start'] 复现失败。
  未推送、未实机。

## 构建 #9 失败:BLX 仍在 + pl_msg 黄金不符(两根因均已定位)

- 现象:strict verify 2 FAIL:golden pl_msg.narc mismatch;
  17 处 BLX 仍在(run 53266741928,commit 30f8584)。
  _start 白名单生效,loader+stub 285/300。
- BLX 根因:导入已 addr|1 仍 BLX,奇偶理论被证伪。差异在
  符号类型:Xzonn 导入是 naked 空函数定义(STT_FUNC Thumb,
  native_namein.c IMPORT 宏),值被 symbols_Pt.ld 覆盖为
  addr|1,同链接编 BL;本模块只有 extern(NOTYPE),绝对赋值
  后仍 NOTYPE,GNU ld --use-blx 按 ARM 编 BLX。#5 偶+extern
  与 #9 奇+extern 均 BLX,与此吻合。
- BLX 修复:新增 src/imports.c,11 导入全部 naked+used 定义
  (仿 Xzonn,含当前未被调用的 CharCode_Compare),保留
  addr|1;integrate.py 拷贝清单与 C_SRCS 加入 imports.c;
  verify 新增门:overlay ELF 11 导入必须存在且 STT_FUNC+
  SHN_ABS+精确 addr|1(旧门缺失/NOTYPE 时空过),仓库门断言
  imports.c 恰好 naked 定义这 11 个。变异新增 NOTYPE 导入、
  缺失导入、imports.c 删 naked 三例。
- pl_msg 根因:不是文本变化。bank 4 嵌入 7 字符版本串
  (XZ_PATCH_VERSION=commit SHA,merge_messages.py
  version[:7]),每 commit 必变。实证:#3/#4/#5 产物 pl_msg
  仅 bank 4 字节 64..77 不同,其余 708 bank 逐字节相同;
  旧黄金注释"#4/#5 逐字节相同"有误,整包黄金永不可能过。
- pl_msg 修复:pl_msg.narc 移出整包黄金,改逐 bank 黄金
  (709 bank 哈希由 #5 产物生成嵌入 verify),bank 4 以
  长度 136+版本字段掩码哈希钉住;不符时打印实际整包
  sha256 与 differing bank 列表。黄金不符另打印实际哈希。
  变异:他 bank 翻转、bank4 版本字段外翻转须拦截,版本
  字段内翻转须放行(正例)。
- 本地验证:clang ARMv5TE Thumb 编译全部 C/汇编零警告,
  imports.o 11 符号全 STT_FUNC Thumb 值;verify 对 #3/#4/#5
  产物 pl_msg 逐 bank 全 PASS;变异 harness 54/54 全拦截
  (含新增 5 例);integrate dry-run 通过。本地无 ARM GNU
  ld,naked 定义使 ld 编 BL 仍属强假设(Xzonn 同链接实证),
  待 CI 构建 BLX 扫描门定论。未推送、未实机。
