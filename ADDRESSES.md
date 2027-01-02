# 日版白金 arm9 函数地址定位记录(第二阶段)

方法:取 Xzonn 仓库 `original_files/Pt/Pt/arm9.bin`(日版,本地分析,
不分发),用 ndspy 解压(BLZ),主段基址 0x02000000,解压后
0x101120 字节。用 capstone 反汇编 Thumb 代码,自建 BL 调用图
(约 29877 条 BL 边),再按 pret/pokeplatinum 美版反编译的函数结构、
参数常量与调用关系逐个匹配。以下地址均为 RAM 地址(Thumb 函数
调用时需 +1)。

置信度说明:**高** = 多条独立证据互相印证(结构、常量、调用点、
与相邻函数的顺序关系);**中** = 主要证据成立但有一环靠推断。
本阶段所有目标函数均为高置信度,但仍未经实机验证。

## 核心函数

| 函数 | 日版地址 | 置信度 |
|---|---|---|
| Pokemon_GetValue | 0x02073CF8 | 高 |
| Pokemon_GetDataInternal | 0x02073D70 | 高 |
| BoxPokemon_GetValue | 0x02073DF8 | 高 |
| **BoxPokemon_GetDataInternal(读钩子点)** | **0x02073E58** | 高 |
| Pokemon_SetValue | 0x020743B8 | 高 |
| Pokemon_SetDataInternal | 0x02074448 | 高 |
| BoxPokemon_SetValue | 0x020744E8 | 高 |
| **BoxPokemon_SetDataInternal(写钩子点)** | **0x02074560** | 高 |
| MessageLoader_GetSpeciesName | 0x0200B1B4 | 高 |
| String_CopyChars | 0x0202391C | 高 |
| String_ToChars | 0x020239E4 | 高 |
| CharCode_Compare | 0x0200220C | 高 |

辅助函数(证据链用):EncodeData 0x0201D274、DecodeData
0x0201D2A0(尾调用 EncodeData)、Pokemon_EncryptData 跳板
0x02077B04、Pokemon_DecryptData 跳板 0x02077B0C、
Pokemon_GetDataChecksum 0x02077B14、BoxPokemon_GetDataBlock
0x02077B34、GF_ASSERT 0x02022628。

## 证据链

### 解密/加密/校验(定位锚点)

- 全 arm9 搜 LCRNG 常量 0x41C64E6D 与增量 0x6073 的字面池,
  命中 5 处;其中 0x0201D2C0 池旁的函数 0x0201D274 是逐 u16
  异或 LCRNG 的 EncodeData(与 math_util.c 一致),0x0201D2A0
  是尾调用它的 DecodeData。
- 0x02077B04 / 0x02077B0C 是两条 `ldr r3,[pc]; bx r3` 跳板,
  字面值分别为 0x0201D275 / 0x0201D2A1,即 Pokemon_EncryptData /
  Pokemon_DecryptData;0x02077B14 是逐 u16 求和的
  Pokemon_GetDataChecksum。调用者全部集中在 0x02073xxx-0x02074xxx
  与 0x02077xxx,即 pokemon.c 所在区域。

### 四个包装函数与两个内部函数

- 按调用点参数常量统计(movs r1,#imm 后 BL):0x02073CF8 有
  548 个调用点,参数分布以 5(物种)、76(是否蛋)、112、161、
  163 等 MON_DATA 参数为主,是 GetValue 家族中调用最多者。
- 0x02073CF8 反汇编:查 partyDecrypted 位(bit0)→ 解密
  +0x88 处 0x64 字节(队伍数据,种子=personality)→ 解密 +8 处
  0x80 字节(数据块,种子=+6 处 checksum)→ 校验和比对,失败
  置 checksumFailed 位(bit2)并调 GF_ASSERT → 调
  0x02073D70 → 重新加密两段。与美版 Pokemon_GetValue 逐行对应。
- 0x02073D70:switch 参数 160-171(队伍专属参数,case 中有
  +0x88 起的字段访问),default 调 0x02073E58,即
  Pokemon_GetDataInternal。
- 0x02073DF8:只查 boxDecrypted 位(bit1,`lsl #30`),只解密
  +8 处 0x80 字节,调 0x02073E58 后加密;92 个调用点。
  即 BoxPokemon_GetValue。
- 0x02073E58:先调 4 次 BoxPokemon_GetDataBlock(参数 0-3),
  再 switch 参数(上限 179),跳转表 0x02073EAE。解码跳转表:
  参数 5→物种 case、76→isEgg、77→hasNickname、117→昵称
  chars case(坏蛋时调 MessageLoader_GetSpeciesName(495,0,dest),
  495 字面值 0x1EF 实测)、119/120→昵称 String case
  (调 String_CopyChars)、179→物种名 case(调
  MessageLoader_GetSpeciesName)。与美版 BoxPokemon_GetDataInternal
  及参数表 generated/pokemon_data_params.txt 完全吻合。
  **注意:MON_DATA_SPECIES_NAME=179,不是上一阶段写的 184。**
  调用点仅 2 处:BoxPokemon_GetValue 与 Pokemon_GetDataInternal
  的 default 分支。
- 写侧对称:0x020743B8(Pokemon_SetValue,校验失败时只加密
  数据块并返回)、0x02074448(Pokemon_SetDataInternal,default
  调 0x02074560)、0x020744E8(BoxPokemon_SetValue,74 个调用点)、
  0x02074560(BoxPokemon_SetDataInternal,switch 上限 179,跳转表
  0x020745B4;参数 118/120 起名 case 中先调
  MessageLoader_GetSpeciesName 再调 CharCode_Compare 比较,
  与美版 pokemon.c:1623-1640 一致;179 case 调
  MessageLoader_GetSpeciesName 的 String 版 0x0200B268 再
  String_ToChars 写进昵称字段)。

### 钩子点选择(对上一阶段设计的修正)

上一阶段计划钩 BoxPokemon_GetValue/SetValue 入口。反编译核查
发现队伍菜单、战斗(battle_lib.c:153)、电视、名人堂等大量
显示路径走的是 Pokemon_GetValue,进化/孵蛋/起名走
Pokemon_SetValue;两个 Pokemon 包装函数把昵称参数转交
Box 内部函数。因此改钩两个内部函数入口
0x02073E58 / 0x02074560,一处覆盖全部四条路径,且进入钩子时
数据已解密。内部函数调用点各只有 2 处,无其他入口。

### MessageLoader_GetSpeciesName 0x0200B1B4

函数体:MessageLoader_Init(1, 0x1A, 0x66<<2=408, heapID) →
MessageLoader_Get(loader, species, dst) → MessageLoader_Free,
与 message.c:336-342 一致(408 即物种名文本库编号)。
调用点 9 处,包括 GetDataInternal 的 117 坏蛋分支与 179 case、
SetDataInternal 的 118/120 起名 case。

### String_CopyChars 0x0202391C / String_ToChars 0x020239E4

string_gf.c 函数顺序与二进制顺序一致:String_Init 0x02023384、
String_Free 0x020233B0、String_Clear 0x020233DC、String_Copy
0x02023404、String_Clone 0x0202345C、……、String_CopyChars
0x0202391C(校验 String 魔数、清 size、逐字拷贝到 EOS)、
String_CopyNumChars 0x02023980、String_ToChars 0x020239E4
(size+1<=dstSize 时 memcpy data+8)、String_GetData
0x02023A20、String_Concat 0x02023A40。结构与顺序双重印证。

### CharCode_Compare 0x0200220C

逐 u16 比较,相等且遇 EOS(0xFFFF 字面池)返回 0,不等返回 1,
与 charcode_util.c:73-85 一致;相邻函数顺序 CopyNumChars
0x020021D0、Length 0x020021F0、Compare 0x0200220C、
CompareNumChars 0x02002238 亦与源码顺序一致。调用点 5 处,
含 SetDataInternal 起名 case 两处。返回值约定确认:0=相等。

### 其他常量确认

- HEAP_ID_SYSTEM = 0(include/constants/heap.h;二进制中
  GetSpeciesName 调用点 r1 恒为 0 亦印证)。
- MON_DATA 参数:SPECIES=5、IS_EGG=76、HAS_NICKNAME=77、
  NICKNAME=117、NICKNAME_AND_FLAG=118、NICKNAME_STRING=119、
  NICKNAME_STRING_AND_FLAG=120、SPECIES_NAME=179、
  CHECKSUM_FAILED=3。跳转表解码与参数表双重确认。

## 入口跳板与重放

两个内部函数入口前 8 字节(实测):

- GetDataInternal: `f0 b5 83 b0 01 91 01 1c`
  push {r4,r5,r6,r7,lr}; sub sp,#0xc; str r1,[sp,#4];
  adds r1,r0,#0
- SetDataInternal: `f8 b5 94 b0 01 91 01 1c`
  push {r3,r4,r5,r6,r7,lr}; sub sp,#0x50; str r1,[sp,#4];
  adds r1,r0,#0

8 字节跳板(ldr r3,[pc]; bx r3; .word hook|1)正好覆盖这
4 条指令,无 BL、无 PC 相对引用,重放包装见 src/hooks.S。
r3 被跳板占用:两函数均不以 r3 传参且使用前先赋值,安全
(反汇编确认)。寄存器/栈约定为标准 AAPCS Thumb,钩子 C 函数
签名与原函数一致即可。

## 代码洞穴结论

- arm9 主段(0x02000000-0x02101120)内**没有 7KB 空洞**:
  最长零填充 300 字节(0x020F8834),且已被 Xzonn 拼音输入法
  loader 占用(config.mk 中 OVERLAY_LDR_ADDR=0x020F8834,
  gen4_binaries.py 强制 loader ≤0x12C 字节且目标全零)。
  其余零区均为数据表零字段,不可用。
- 主段之后 0x02101120-0x021D0180 是 BSS(全局变量,存档指针
  0x02101140 在此),不可放代码;overlay 区最高到 0x0226FFC0
  (overlay16 末端),其上是堆 arena。
- 可行方案:仿 Xzonn 拼音模块做 arena 划拨——模块放在
  0x0226FFC0 起的拼音 overlay 之后(或并入同一 overlay 模块),
  在 gen4_binaries.py 中把 arena-low 指针(arm9 偏移 0xC27AC)
  再上移模块大小。模块体积实测(clang ARMv5TE Thumb -Os):
  .text 约 1304 字节(含记录转换辅助函数)、日文名表
  .rodata 5952 字节,合计约 7.3KB。
- 未验证风险:模块加载时机。Xzonn 靠 overlay60 静态初始化
  加载拼音 overlay 并常驻;若标题/继续画面在 overlay60 加载
  前就调用 Get/SetValue,跳板会跳进未加载内存。缓解办法:
  (a) 跳板先到 arm9 内小 stub 检查模块魔数,未加载则调
  FS_LoadOverlay(0x020C82F8,见 symbols_Pt.ld)再跳;
  stub 需约 64 字节 arm9 空间,可与拼音 loader 共用
  0x020F8834 零区剩余部分(需构建实测 loader 实际大小);
  (b) 把加载注入更早的静态初始化。两者均未验证。

## 编译验证

本机无 devkitARM。用 clang 23 `--target=armv5te-none-eabi
-mthumb -Os -ffreestanding` 编译 src/name_display.c 与
src/hooks.S 均通过,产出目标文件(.text 0x518、.rodata
0x1740、.bss 8 字节)。仅为语法/目标文件级验证:未链接、
未与 Xzonn 构建集成、未在 melonDS 运行。

## 主角/劲敌预设名(2027-01-02 新增,静态复核,未实机)

用户确认主角/劲敌均为游戏预设名,要求显示中文、存档保持日文,
不取中文名、不用拼音输入法。以下地址在本机用 ndspy 解压 Xzonn
克隆 `original_files/Pt/Pt/arm9.bin`(基址 0x02000000)+ capstone
Thumb 反汇编 + 全 arm9 BL 调用图扫描复核:

| 函数 | 日版地址 | 入口字节(前 8) | 证据 |
|---|---|---|---|
| MiscSaveBlock_RivalName | 0x02027420 | 014940187047c046 | `ldr r1,[pc,#4]; adds r0,r0,r1; bx lr; nop`,字面量 0x724;arm9 内 BL 调用点仅 2 处:0x0200B404(StringTemplate_SetRivalName 内)与 0x02078A66(劲敌战 Trainer_Encounter) |
| MiscSaveBlock_SetRivalName | 0x0202742C | 021c081c0249034b | `adds r2,r0; adds r0,r1; ldr r1,[pc,#8](=0x724); ldr r3,[pc,#12](=String_ToChars 0x020239E5); adds r1,r2,r1; movs r2,#8; bx r3`;arm9 内无 BL 调用者(开局 overlay 调用) |
| TrainerInfo_SetNameFromString | 0x02025A94 | 024b021c081c111c | `ldr r3,[pc,#8](=String_ToChars); adds r2,r0; adds r0,r1; adds r1,r2; movs r2,#8; bx r3`;arm9 内无 BL 调用者 |
| TrainerInfo_Name | 0x02025AA4 | 7047... | `bx lr`(名字是 TrainerInfo 首字段);不钩,见 DESIGN |
| StringTemplate_SetPlayerName | 0x0200B3D4 | 38b5051c101c0c1c | `push {r3,r4,r5,lr}; adds r5,r0; adds r0,r2; adds r4,r1; bl TrainerInfo_Name; adds r1,r0; ldr r0,[r5,#0xc]; bl String_CopyChars; ldr r2,[r5,#0xc]; adds r0,r5; adds r1,r4; movs r3,#0; bl SetStringTemplateArg(0x0200B384); pop {r3,r4,r5,pc}` |
| StringTemplate_SetRivalName | 0x0200B3F8 | 38b5051c101c0c1c | 与上对称,先 bl 0x02073F8 取 misc 再 bl RivalName getter;不直接钩,靠 getter 转换 |
| SetStringTemplateArg | 0x0200B384 | f8b5051c28680e1c | 参数 (template, idx, String*, flag) |

签名确认:String_ToChars(String* src, u16* dest, u32 maxLen),
String_CopyChars(String* dest, const u16* src)。

预设名表:Xzonn `texts/Pt/zh_Hans/opening_name.json`(文本库 421,
90 条),去重 49 对,剔除菜单项じぶんできめる后 48 对,中日两侧
均无碰撞(脚本核对);ジュン→阿驯。`tools/gen_preset_names.py`
用 CharTable.txt 编码生成 `src/preset_names.h`(1536 字节)。
文本 421 保持中文(选择列表中文显示,靠 setter 反查存日文)。

钩子路由:劲敌 getter/setter、主角 setter、主角对话全部走
arm9 loading stub(选择子 2/3/4/5,stub 第二轮修复后 192
字节 clang 实测;构建 #4 实测 loader+stub 合计 284/300,
第二轮估算约 292~300,构建断言为准),不直跳 overlay,
**未实机验证**。setter 入口含 PC 相对 ldr,不重放,整段
重实现;非预设名行为与原函数一致。劲敌 getter 的 arm9 内
BL 调用点经日版 arm9 调用图扫描仅 2 处(见上表);overlay
内调用者未经二进制枚举,经 StringTemplate_SetRivalName
间接到达的路径以 pret 源码为准。
