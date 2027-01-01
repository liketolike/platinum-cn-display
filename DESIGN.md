# 白金"显示层补丁"设计说明

目标:基于 Xzonn《宝可梦》第四世代汉化修正补丁(白金,日版 ROM),
游戏界面全中文、宝可梦在队伍/盒子/状态页/战斗等处显示中文物种名;
但存档里宝可梦的昵称字段保持日文物种名,官方 PKHeX 打开显示日文名,
合法性不受影响。先只做白金。

状态:**第三阶段:原型完成、构建已搬到 GitHub Actions,未实机验证。** 下文逐项标注
[查证] / [推测] / [未验证]。

## 核心思路:只钩两个中心函数

[查证] 反编译 pret/pokeplatinum(美版)显示,昵称的读写高度集中:

- 显示侧:队伍菜单、状态页、战斗血条与战斗文本、华丽大赛、交换动画、
  培育屋、电视节目等,全部经 `StringTemplate_SetNickname`
  (src/string_template.c)→ `BoxPokemon_GetValue(MON_DATA_NICKNAME_STRING)`;
  PC 盒子(src/applications/pc_boxes/application_manager.c)、GTS 列表等
  也直接读 `MON_DATA_NICKNAME[_STRING]`。
- 写入侧:生成(`Pokemon_InitWith`→`sub_02073E18`)、孵蛋
  (src/egg_hatch.c)、进化改名与脱壳忍者(src/evolution.c)全部经
  `Pokemon_SetValue(MON_DATA_SPECIES_NAME)`,最终在
  `BoxPokemon_SetDataInternal`(src/pokemon.c)的
  `MON_DATA_SPECIES_NAME` 分支把物种名写进昵称字段。

因此不需要逐个界面打补丁,只需在 arm9 常驻代码里钩住两个中心函数
入口。**第二阶段修正**:不能只钩 `BoxPokemon_GetValue/SetValue`——
队伍菜单、战斗(battle_lib.c:153)等大量路径走 `Pokemon_GetValue`,
进化/孵蛋/起名走 `Pokemon_SetValue`,两者都把昵称参数转交
`BoxPokemon_GetDataInternal`(日版 0x02073E58)/
`BoxPokemon_SetDataInternal`(日版 0x02074560)。钩这两个内部函数
入口一次覆盖全部四条路径,且进入钩子时数据已解密。地址定位证据
见 ADDRESSES.md。

1. **读钩子**:参数为昵称(117/119/120)且 `hasNickname==FALSE` 时,
   不返回存档里的日文昵称,而是按物种编号查中文物种名文本
   (`MessageLoader_GetSpeciesName`,汉化版物种名表已是中文)返回;
   蛋返回中文"蛋",不泄露蛋内物种;有真昵称时原样返回。
2. **写钩子**:
   - `MON_DATA_SPECIES_NAME`(**179**,第二阶段修正:上一阶段误写 184;跳转表上限与参数表双重确认):写入内嵌日文物种名表中的日文名,
     而不是中文物种名。覆盖生成/捕获/领取/孵化/进化/脱壳忍者。
   - 起名界面 `MON_DATA_NICKNAME_AND_FLAG`(118)/
     `MON_DATA_NICKNAME_STRING_AND_FLAG`(120):输入等于中文物种名
     (起名界面初始文本经读钩子显示为中文,玩家直接确认就会走这里)
     或等于日文物种名时,存日文名且 `hasNickname=FALSE`;
     其他输入视为真昵称原样存(中文昵称仍会破坏官方 PKHeX 合法性,
     与 Xzonn 现成版相同,需提醒用户不要起中文昵称)。
   - `MON_DATA_NICKNAME[_STRING]` 写入中文"蛋"名或中文物种名时
     (培育屋产蛋 src/overlay005/daycare.c 两处写蛋名、一处写物种名)
     替换为日文对应名。蛋的昵称字段在原版是日文"タマゴ",
     PKHeX 合法性要求蛋名与语言一致,必须处理。

[查证] Xzonn 码表 `files/CharTable.txt` 中假名保持原编码位置
(0x0001~0x01FF 为原有字符,汉字 0x01FF 起追加),所以日文昵称字符串
在汉化版中的字节与日文原版完全一致,显示也正常。
日文物种名表可直接由仓库 `texts/DP/zh_Hans/monsname.json` 的
`original` 字段生成(496 条,含蛋/坏蛋),已生成
`src/jp_species_names.h`(5952 字节)并校验编码。

[查证] 游戏内交换预设昵称在文本文件 369(`fld_trade.txt`,仅 8 条昵称,
无对话)。构建时让该文件保持日文(Xzonn 日文名版正是跳过 369 与
408 两个文件),预设昵称即为日文,显示时按真昵称原样显示,合法。
物种名文件 408(`monsname.txt`)保持中文供显示。

## 改动点清单

| # | 位置 | 改动 | 难度 | 风险 |
|---|---|---|---|---|
| 1 | 文本构建 merge_messages | 只跳过 369(预设昵称),408 物种名保持中文 | 低 | 低 |
| 2 | arena 划拨常驻模块 | hook 代码 + 日文名表(约 7.3KB) | 中 | arm9 内无 7KB 洞穴(已查证);仿拼音 overlay 划拨 arena;加载时机未验证 |
| 3 | `BoxPokemon_GetDataInternal` 0x02073E58 入口跳板 | 读钩子(中文显示) | 中 | 地址已定位(高置信度);入口 8 字节重放见 hooks.S;未实机 |
| 4 | `BoxPokemon_SetDataInternal` 0x02074560 入口跳板 | 写钩子(日文存档) | 中 | 同上;起名/蛋名替换逻辑需实测 |
| 5 | symbols_Pt.x | 新增原函数与被调用函数的日版地址 | 中 | 地址找错即崩,需逐个核对 |
| 6 | patches.ld.S / Makefile | 新增补丁段与对象 | 低 | 沿用 Xzonn 现有机制 |

不需要改的:[查证] 图鉴(直接查物种名表,已中文)、招式/道具/特性名
(文本已中文)、朋友公园字符转换(Xzonn 已有补丁)、拼音输入法 overlay。

## 已知副作用与边界

- 记录类系统已按用户要求纳入范围,逐个查清存储格式,见下节
  "记录类系统处理"。结论:多数系统存物种编号或物种+昵称标记,
  主钩子自动覆盖;少数存昵称字符串的,用转换辅助函数在
  存储/显示边界处理,不需要逐个界面打补丁。
- [推测] 神秘礼物宝可梦的预设昵称来自配信数据本身(日文),
  不经物种名表,应不受影响;未逐个核查配信领取代码。
- [推测] 从日文版交换/传输来的无昵称宝可梦,昵称字段是日文名,
  读钩子按物种显示中文,符合目标;带真昵称的显示昵称原文。
- 主角/劲敌名、盒子名、邮件、简易会话词语不在本方案范围:
  若用中文输入(拼音输入法)给它们起名,存档里仍是中文编码,
  官方 PKHeX 会乱码。用户现有存档为日文名,保持不动即可。
- [查证] 坏蛋(checksumFailed,参数 3)时原版读昵称返回坏蛋名
  (中文物种名表 495 号);原型读钩子已补处理:直接走原函数。

## 记录类系统处理(2027-01-01 用户确认纳入)

目标:一切把宝可梦名字写进存档的记录,存档里存日文名
(拿回日文版看不乱码),汉化版里查看尽量显示中文名。
逐个查 pret/pokeplatinum 反编译的存储格式与读写路径,分三类:

### A. 主钩子自动覆盖,无需额外改动 [查证]

- **冒险记录主体**:捕获/打倒事件存物种编号+性别
  (JournalEntryMon),地点/训练家事件存 ID。显示时查物种名表
  (中文),存档与语言无关。
- **电视节目绝大多数栏目**:存物种+性别+语言+hasNickname,
  仅有真昵称时才存昵称字符串(TVSegment_TryGetPokemonNickname)。
  无昵称显示中文物种名,有昵称显示昵称原文,存档天然日文。
- **对战录像**:RecordedPokemon 存物种+hasNickname+昵称,
  且 Pokemon_ToRecordedPokemon 直接拷贝昵称字段原文
  (不经读钩子),存的是日文;回放时经 Pokemon_GetValue
  显示中文。
- **宝可表历史**:只存物种编号+图标,不存名字。
- **邮件/简易会话**:存词语 ID 与图标,显示查文本表。
  (注:Xzonn 重排过简易会话词语,跨版本看邮件是汉化版固有
  问题,不在本方案范围。)
- **培育屋、GTS 寄放、盒子/队伍本身**:存宝可梦结构体,
  主钩子覆盖。
- **图鉴、比赛/开拓区统计、游戏记录计数**:物种编号或数字。

### B. 存昵称字符串,需边界转换(可做到存日文+显示中文)

统一办法:模块提供转换辅助函数(已写入原型 name_display.c)。
存储边界:名字等于中文物种名 → 存日文名;真昵称原样。
显示边界:存的名字等于日文物种名 → 显示中文名;真昵称原样。
物种已知时按物种比对;物种未知时反查全部物种名
(记录创建/显示时才跑,线性扫描可接受)。歧义:真昵称恰好
等于物种名时按"无昵称"处理,显示为另一语言物种名,
存档仍日文,可接受。不需要给读钩子加全局"原始模式"开关
(原型保留了该开关作兜底,但优先边界转换,避免开关状态
泄漏到其他调用)。

| 系统 | 存储格式 | 写入点 | 显示点 | 难度/风险 |
|---|---|---|---|---|
| 名人堂 | 物种+昵称字符串(HallOfFamePokemon) | HallOfFame_AddEntry(arm9) | PC 名人堂读取函数(arm9);通关动画走 Pokemon_GetValue 自动中文 | 低:两处 arm9 函数入口转换 |
| 对战塔 Wi-Fi 记录队伍 | 物种+昵称字符串(FrontierPokemon,无昵称标记) | CopyPokemonToFrontierMon(battle_tower.c,arm9) | 还原为 Pokemon 后经读钩子显示;写入时转日文即可 | 低 |
| 换装相册 | 物种+昵称字符串(PhotoPokemon) | PhotoPokemon_SetDataFromMon(image_clips.c,arm9,static 函数) | 还原 Pokemon 后显示;同上只改写入 | 低-中:static 函数需定位地址或改调用点 |
| 电视"名字鉴定"栏目 | 物种+昵称字符串(无条件存昵称,唯一例外) | TVSegment_Save_RateThatNameChange(tv_segment.c) | TVSegment_LoadMessage_RateThatNameChange 同文件转换 | 低 |
| 冒险记录在线事件(GTS/交换得到宝可梦) | 只存名字字符串 12 字,不存物种 | JournalEntry_CreateEventGotPokemonGTS/FromTrade(journal.c,arm9)反查中文名转日文 | JournalEntry_GetOnlineEventTrade(journal.c)解包时反查日文名转中文,只改 RAM 副本 | 中:反查 496 条;真昵称与物种名重名歧义同上 |

以上写入/显示点均在 arm9(冒险记录显示解包也在 arm9),
地址定位需求:每个函数入口地址,用与 ADDRESSES.md 相同
方法(调用图+结构特征)可定位,本阶段未逐个定位。

### C. 只能存日文、显示日文,或做不到

- 游戏内交换预设昵称:按真昵称显示日文(设计如此,合法优先)。
- 主角/劲敌/盒子名等玩家自起名字:存什么显示什么;
  中文输入则存档中文、PKHeX 乱码,方案不处理。
- 已在现成汉化版里生成的旧记录(中文名已写入存档):
  显示边界转换只认日文物种名,旧中文记录在汉化版显示正常,
  拿回日文版仍乱码,无法追溯修复(除非另做存档迁移工具)。
- 神秘礼物配信卡片文本等来自配信数据,不经本方案。

## 未验证项(没有 K 的 ROM/实机无法确认)

第二阶段已解决:六个目标函数日版地址(ADDRESSES.md,高置信度)、
入口指令重放、CharCode_Compare 返回约定(0=相等)、
HEAP_ID_SYSTEM=0、MON_DATA 参数编号(SPECIES_NAME=179)、
arm9 无 7KB 洞穴(改 arena 划拨方案)、原型 clang
ARMv5TE Thumb 目标文件级编译通过。

第三阶段进展:
- 加载时机:overlay 60 身份/时机未查清,不能假设标题前已加载;
  已设计 arm9 stub(152 字节,clang 组装实测)查魔数+幂等加载+
  失败回退原函数,模块并入拼音 overlay 0,loader 拆
  Pinyin_LoadOnce 并删白金死代码,估算 loader+stub 222~262/300
  字节,构建时断言实测。见 LOADING.md。
- 记录 B 类五处九个函数日版地址全部定位(高置信度,未实机),
  边界转换钩子已写入原型 src/record_hooks.c;调用点改写优先,
  三处入口跳板用 push {r3,lr} 12 字节版+构建时生成的重放桩。
  TV 显示取 segment 的结构体偏移为美版推导,已加指针 sanity
  检查与回退。对战塔/相册真昵称风险已加写钩子缓解
  (117/119 写非物种名时置 hasNickname),影响面未评估。
  见 RECORD_ADDRESSES.md。
- 构建:本机未完整构建(无 devkitARM/字库字体,且克隆内容触发
  执行风险检查,未获准运行其脚本);已准备可推送仓库与
  GitHub Actions workflow(照搬 Xzonn CI:Windows 预构建字库+
  devkitARM 容器),接入脚本 tools/integrate.py 锚点 dry-run
  通过,模块 clang 编译通过。见 BUILD_REPORT.md 与 repo/。

仍未验证:
1. Actions 构建能否跑通(loader+stub 实际大小、overlay 体积、
   arena 上移量、369/408 文本校验、跳板字节校验)。
2. 模块加载时机实机行为(冷启动/继续/软重置两种加载顺序)。
3. TV 显示 segment 偏移、记录钩子全部实机行为。
4. 与拼音输入法共存、arena 再划约 7.9KB 后堆峰值。
5. 全部实机行为(见 TESTING.md 清单)。

## 需要 K 实机验证的清单(melonDS,先备份存档)

显示(应为中文物种名):
- [ ] 队伍菜单、状态页(昵称行与物种行)、PC 盒子列表与预览
- [ ] 野生战斗(敌方名、我方血条、"去吧"等文本)、训练家战斗
- [ ] 图鉴列表与详情
- [ ] 对话文本中提到宝可梦名处(培育屋、名字鉴定师、电视)
- [ ] 蛋在队伍/盒子显示为"蛋",不显示蛋内物种
- [ ] 有真昵称的宝可梦显示昵称原文;游戏内交换的显示日文预设昵称

存档合法性(官方 PKHeX 打开 .sav):
- [ ] 新抓一只:昵称显示日文物种名,合法性无报错
- [ ] 进化一只无昵称的:昵称变为进化后日文名,合法
- [ ] 孵蛋:蛋阶段昵称为日文"タマゴ",孵化后为日文物种名,合法
- [ ] 起名界面直接确认(不改字):存档里仍是日文名且未标记昵称
- [ ] 起一个日文假名昵称:正常保存、显示昵称
- [ ] 游戏内交换一只:预设昵称为日文,合法
- [ ] 旧存档宝可梦(日文版抓的)显示中文名,PKHeX 仍日文名合法

回归:
- [ ] 存档/读档、进出道馆等长流程不崩;与穿墙等金手指共存情况
- [ ] 把存档换回日文原版 ROM 能正常读,名字为日文

## 原型文件

- `src/name_display.c`:读/写钩子+记录转换辅助函数
  (clang ARM 目标文件级编译通过,未实机)
- `src/record_hooks.c`:记录 B 类边界转换钩子(同上)
- `src/stub.S`:arm9 加载 stub(同上)
- `tools/integrate.py`:接入 Xzonn 构建(锚点 dry-run 通过)
- `repo/`:可推送的 GitHub 仓库内容与 Actions workflow
- `src/hooks.S`:入口跳板与重放包装(同上)
- `ADDRESSES.md`:日版地址定位过程与证据链
- `src/jp_species_names.h`:生成的日文物种名编码表(已校验)
- `tools/gen_jp_names.py`:名表生成脚本
- `BUILD.md`:Xzonn 构建流程与接入点说明
