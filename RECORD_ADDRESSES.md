# 记录 B 类五处日版地址定位(第三阶段子任务 B)

方法与 ADDRESSES.md 相同:Xzonn 仓库日版 `arm9.bin` 解压(BLZ)后
基址 0x02000000、长 0x101120,capstone 反汇编 Thumb,自建 BL
调用图(27893 条边;锚点校验:Pokemon_GetValue 0x02073CF8 调用点
548 个、BoxPokemon_GetDataInternal 0x02073E58 调用点 2 个,与
ADDRESSES.md 一致),再按 pret/pokeplatinum 美版源码的函数顺序、
MON_DATA 参数常量、结构体偏移与调用关系匹配。地址均为 RAM
地址,Thumb 调用需 +1。本地分析,不分发 ROM。

置信度:**高** = 结构/常量/调用点/相邻顺序多条独立证据互证;
**中** = 主要证据成立但有一环靠推断。以下九个目标函数均为
**高**,但全部**未经实机验证**。

## 汇总

| # | 函数 | 日版地址 | 置信度 | arm9 内调用点 |
|---|---|---|---|---|
| 1a | HallOfFame_AddEntry(写) | 0x0202DB50 | 高 | 0x0205256C(唯一) |
| 1b | HallOfFame_GetEntryPokemonData(PC 读取) | 0x0202DD9C | 高 | 无(调用者在 overlay) |
| 2 | CopyPokemonToFrontierMon(写,static) | 0x0204A5D8 | 高 | 0x0204A734(唯一,在 SaveTeamToTowerRecord 内) |
| 3 | PhotoPokemon_SetDataFromMon(写,static) | 0x020294DC | 高 | 0x02029568、0x02029F92 |
| 4a | TVSegment_Save_RateThatNameChange(写) | 0x0206CEC0 | 高 | 0x020488AC(唯一,scrcmd_tv_broadcast) |
| 4b | TVSegment_LoadMessage_RateThatNameChange(显示,static) | 0x0206CEF8 | 高 | 无 BL;函数指针在节目表 0x020EF67C |
| 5a | JournalEntry_CreateEventGotPokemonFromTrade(写) | 0x0202BCC4 | 高 | 无(调用者在 overlay) |
| 5b | JournalEntry_CreateEventGotPokemonGTS(写) | 0x0202BD94 | 高 | 无(调用者在 overlay) |
| 5c | JournalEntry_GetOnlineEventTrade(显示解包,static) | 0x0202C0F4 | 高 | 0x0202BFF4(唯一,在 JournalEntry_GetOnlineEvent 内) |

static 函数均有独立入口(未被内联),可直接在入口挂钩子,
不必改调用点;例外与更优改法见各节"改法建议"。

辅助函数(证据链/改法用,均为高置信度):
Pokemon_GetValue 0x02073CF8、Pokemon_SetValue 0x020743B8、
String_Init 0x02023384、String_Free 0x020233B0、
String_CopyChars 0x0202391C、String_ToChars 0x020239E4、
GF_ASSERT 0x02022628、Heap_Alloc 0x02017DEC、
MessageLoader_GetSpeciesName 0x0200B1B4。

入口跳板注意:[查证] 九个入口前 8 字节均无 BL、无 PC 相对引用,
可重放;但其中四个 r3 是活入参,8 字节
`ldr r3,[pc]; bx r3` 跳板会破坏 r3,必须改用 12 字节跳板
(前 12 字节仍为简单指令,可重放后跳回 +12)或改调用点/
函数指针:

- r3 活入参:HallOfFame_GetEntryPokemonData(r3=输出结构体)、
  PhotoPokemon_SetDataFromMon(r3=yPos,另有栈上第 5 参 priority)、
  两个 JournalEntry_CreateEventGotPokemon*(r3=pokemonGender,
  另有栈上第 5 参 heapID)。
- r3 非入参:其余五个,8 字节跳板可用。

## 1. 名人堂

签名(美版 hall_of_fame_entries.h,日版寄存器顺序与之吻合):

```c
void HallOfFame_AddEntry(HallOfFame *hallOfFame, const Party *party, const RTCDate *date);
void HallOfFame_GetEntryPokemonData(const HallOfFame *hallOfFame, int entryIndex,
                                    int pokemonIndex, PCHallOfFamePokemon *pcHallOfFameMon);
```

结构体偏移[查证,日版反汇编逐字段核对]:

- HallOfFamePokemon(0x3C 字节):species +0x00(u16)、level +0x02、
  form +0x03、personality +0x04、OTID +0x08、**nickname +0x0C**
  (u16[11])、OTName +0x22(u16[8])、moves +0x32(u16[4])。
- HallOfFameEntry(0x16C 字节):pokemon[6] 后 year +0x168、
  month +0x16A、day +0x16B。
- HallOfFame:entries[30],nextEntryIndex +0x2AA8、
  totalEntriesCount +0x2AAC,总长 0x2AB0。
- PCHallOfFamePokemon:nickname(String*) +0x00、OTName(String*)
  +0x04、personality +0x08、OTID +0x0C、**species +0x10**、
  level +0x12、form +0x13、moves +0x14。

证据链:

- 全 arm9 按 Pokemon_GetValue 参数序列搜索
  (76 蛋判定→5 物种→161 等级→112 形态→0 性格值→7 OTID→
  54..57 招式→119 昵称 String→145 OT 名 String),唯一命中
  0x0202DBD0 起的调用簇,所在函数入口 0x0202DB50。
- 函数内常量与结构:nextEntryIndex(+0x2AA8)<30 断言、
  totalEntriesCount(+0x2AAC)>=9999(0x270F 字面池)直接返回、
  条目地址 = 基址 + nextEntryIndex*0x16C(0x5B<<2)、
  String_Init(11,0)、清零 0x5A<<2=360 字节、循环步长 0x3C、
  nickname 以 String_ToChars 写 +0x0C(长 11)、OTName 写
  +0x22(长 8)、无 String 时两处写 0xFFFF、日期三字段、
  nextEntryIndex 回绕 30、totalEntriesCount++。与美版
  HallOfFame_AddEntry 逐行对应。
- 相邻顺序与源码一致:SaveSize(返回字面值 0x2AB0)、Init
  (尾调用清零)在其前;其后依次 GetStoredEntriesCount
  0x0202DCF0、GetEntryNum 0x0202DD1C、GetEntryPokemonCount
  0x0202DD50(步长 0x3C 数 species!=0)、
  **GetEntryPokemonData 0x0202DD9C**、GetEntryDate 0x0202DE1C。
- GetEntryPokemonData 本体:条目回溯
  (nextEntryIndex-1-entryIndex,负数 +30)、*0x16C + pokemonIndex*0x3C
  定位,字段搬运偏移与上表一致,两次 String_CopyChars
  (0x0202391C)分别读 +0x0C 昵称、+0x22 OT 名,招式循环 4 次。
  arm9 内无调用点,与美版调用者在 PC 名人堂 overlay 一致[推测]。

改法建议:两处都可"调原函数后转换",物种已知,按物种比对。

- 写:AddEntry 返回后,刚写入条目为
  entries[(nextEntryIndex-1+30)%30],遍历 6 只,species!=0 时
  把 nickname(+0x0C)中文物种名→日文名
  (NameDisplay_ConvertForStorage)。注意 totalEntriesCount>=9999
  时原函数直接返回未写新条目,此时转换的是上一条,转换幂等
  (已是日文名则不变),无害[推测]。
- 显示:GetEntryPokemonData 返回后,pcMon->species(+0x10)已知,
  把 pcMon->nickname(String*,+0x00)内容经 String_ToChars
  (0x020239E4)取出、日文物种名→中文名后 String_CopyChars
  (0x0202391C)写回。r3 活入参,跳板需 12 字节版。

## 2. 对战塔 Wi-Fi 队伍

签名:`static void CopyPokemonToFrontierMon(FrontierPokemon *frontierMon, Pokemon *mon)`
(r0=frontierMon,r1=mon)。

FrontierPokemon 偏移[查证](总长 0x38):
species/form 位域 +0x00(u16 低 11 位物种、高 5 位形态)、
item +0x02、moves +0x04(u16[4])、otID +0x0C、personality +0x10、
combinedIVs +0x14、evList +0x18(u8[6])、combinedPPUps +0x1E、
language +0x1F、ability +0x20、friendship +0x21、
**nickname +0x22**(u16[11])。

证据链:

- GetValue 参数序列 5→112→6 全 arm9 唯一命中 0x0204A5E6 起,
  函数入口 0x0204A5D8;其后招式/PP 提升循环(54+i、62+i,
  combinedPPUps 按 i*2 移位或入 +0x1E)、12 语言→+0x1F、
  7 OTID→+0x0C、0 性格值→+0x10、175 combinedIVs→+0x14、
  13+i 努力值循环 6 次→+0x18、10 特性→+0x20、9 亲密度→+0x21、
  最后 117 昵称 chars 直写 +0x22。与美版逐行对应。
- species/form 位域掩码操作(字面池 0xFFFFF800 一类)与
  11/5 位域吻合。
- 相邻顺序:其前 CheckIfRibbonsEarned 0x0204A5A4
  (模式 5/0/6/4 判定、连胜 <50),其后 SaveTeamToTowerRecord
  0x0204A6FC(分配 0xA8=3*0x38、清零、循环 3 只步长 0x38,
  在 0x0204A734 调用本函数)、BattleTower_GetIVsFromTrainerID
  0x0204A760(阈值 100/120/140/160/180/200/220)。
  与 battle_tower.c 顺序一致。

改法建议:入口钩子调原函数后转换:物种 =
*(u16*)frontierMon & 0x7FF,nickname(+0x22)中文物种名→日文名。
显示侧无需改[查证,美版源码]:还原 FrontierPokemon_InitPokemon
在 overlay104,先 Pokemon_InitWith(无昵称标记)再
Pokemon_SetValue(117, nickname)写回昵称字段(117 写入不改
hasNickname),读钩子按物种显示中文。

**风险[推测,美版源码推导]**:Wi-Fi 队伍的 combinedIVs 由
GetValue(175) 取得,不含 setSpeciesAsNickname 位(bit30=0),
还原时走 117 写回分支;若原宝可梦有真昵称,还原后
hasNickname 仍为 FALSE,读钩子会显示中文物种名而非真昵称
(原版显示真昵称)。换装相册还原同理(见下)。可选缓解:
写钩子处理 117/119 时,若写入名既非中文也非日文物种名,
顺带置 hasNickname=TRUE;影响面需另行评估,本阶段未验证。

## 3. 换装相册

签名:`static void PhotoPokemon_SetDataFromMon(PhotoPokemon *photoMon,
Pokemon *mon, u8 xPos, u8 yPos, s8 priority)`
(r0/r1/r2/r3 + 栈上 priority)。

PhotoPokemon 偏移[查证](总长 0x38):
personality +0x00、otID +0x04、**species +0x08**(u16)、
**nickname +0x0A**(u16[11])、trainerName +0x20(u16[8])、
priority +0x30(s8)、xPos +0x31、yPos +0x32、form +0x33、
trainerGender +0x34。

证据链:

- GetValue 参数序列 5→117→0→7→112 全 arm9 唯一命中
  0x020294EC 起,函数入口 0x020294DC;species 写 +0x08、
  117 昵称直写 +0x0A、性格值 +0x00、OTID +0x04、
  form 写 +0x33,xPos/yPos/priority 分别写 +0x31/+0x32/+0x30
  (priority 从栈上第 5 参 ldrsb 取)。
- 相邻顺序与 image_clips.c 一致:其前
  DressUpMonSprite_GetPhotoPosition 0x02029488(两次 BLX 到
  overlay、<256 与 >-128 断言),其后
  PhotoPokemon_SetFromDressUpMonSprite 0x02029540
  (0x02029568 调用本函数)、PhotoPokemon_SetTrainerNameAndGender
  0x02029570(String_ToChars 写 +0x20 长 8、性别写 +0x34)、
  PhotoPokemon_CopyToPokemonInternal 0x02029588
  (Pokemon_InitWith 0x02073608 物种取 +0x08、SetValue 117
  昵称取 +0x0A、SetValue 112 形态取 +0x33)。
- 第二个调用点 0x02029F92 在 ContestPhoto_SetMon 内
  (photoMon 偏移 +8、GetDefaultPhotoPosition 后调用),
  与美版两处调用(经 SetFromDressUpMonSprite 与 ContestPhoto_SetMon)
  吻合。

改法建议:入口钩子调原函数后转换:species 在 +0x08,
nickname(+0x0A)中文物种名→日文名。r3 活入参且有栈参,
跳板需 12 字节版,包装函数签名须含第 5 参原样转发;
或改两处 BL 调用点(0x02029568、0x02029F92)指向包装函数,
包装内调原入口,避开跳板。显示侧同第 2 节:还原经
CopyToPokemonInternal(0x02029588)SetValue 117 写回,
读钩子显示中文;真昵称被物种名覆盖的风险同第 2 节。

## 4. 电视"名字鉴定"

签名:

```c
void TVSegment_Save_RateThatNameChange(FieldSystem *fieldSystem, Pokemon *mon);
static int TVSegment_LoadMessage_RateThatNameChange(FieldSystem *fieldSystem,
                                                    StringTemplate *template, TVEpisode *episode);
```

TVSegment_RateThatNameChange 偏移[查证](总长 0x1C):
**species +0x00**(u16)、gender +0x02、language +0x03、
metGame +0x04、填充 +0x05、**nickname +0x06**(u16[11])。

证据链:

- 辅助函数先定位:TVSegment_GetPokemonNickname 0x0206C6D0
  (String_Init(64,heapID)→GetValue 119→String_ToChars 长 11→
  String_Free),全 arm9 **仅一个调用点** 0x0206CEE4;
  TVSegment_CopyPokemonValues 0x0206C700
  (GetValue 5/111/12/122 依次写 *species/*gender/*language/
  *metGame,参数序列全 arm9 唯一)。
- 调用点所在函数入口 0x0206CEC0:栈上 segment(sp+4),
  CopyPokemonValues(mon, &species, +2, +3, 栈上 +4),
  GetPokemonNickname(4=HEAP_ID_FIELD1, segment+6, mon),
  FieldSystem_SaveTVSegment 0x0206C638(fieldSystem, **2**=
  TV_PROGRAM_TYPE_TRAINER_SIGHTINGS, **10**=
  TV_PROGRAM_SEGMENT_RATE_THAT_NAME_CHANGE, segment)。
  常量 2/10 与美版一致。arm9 内唯一调用点 0x020488AC,
  与美版 scrcmd_tv_broadcast.c 调用吻合。
- 紧随其后 0x0206CEF8 即显示函数:取 segment 指针
  (BLX 0x02245698,overlay006 的 TVEpisode_GetSegment),
  SetTemplateTrainerName 0x0206C698(template,0,episode)、
  SetTemplatePokemonSpecies 0x0206C73C(template,1,species=
  ldrh[seg],gender=[seg+2],language=[seg+3],metGame=[seg+4])、
  SetTemplate 0x0206C65C(template,2,nickname=seg+6,gender,
  language,1),返回 LCRNG_RandMod(5)+0x11。与美版逐行对应。
- 节目表互证:0x020EF62C 起的 sTrainerSightingsSegments
  (每项 8 字节 load/isEligible 函数指针)第 **10** 项 =
  {0x0206CEF9, 0x0206CF5D},即本显示函数与紧随其后的
  IsEligible_RateThatNameChange 0x0206CF5C;第 8 项为
  HappyHappyEggClub、第 13 项为 UndergroundTreasuresCorner,
  与节目 ID 常量表一致。相邻函数顺序亦与 tv_segment.c 一致
  (HappyHappyEggClub 的 Load/IsEligible 在前,Underground 的
  Save 0x0206CF7C 在后)。

改法建议:

- 写:**不能**调原函数后转换——segment 是栈上局部变量,
  原函数内已拷入存档。两个可行点:
  (a) 改原函数内 BL 调用点 0x0206CEF0(调
  FieldSystem_SaveTVSegment 处)指向桩:此时 r3=segment,
  物种 [r3]、昵称 r3+6,桩内中文物种名→日文名后尾调
  0x0206C638,其余寄存器原样;
  (b) 入口钩子重实现 Save:依次调 CopyPokemonValues
  0x0206C700、GetPokemonNickname 0x0206C6D0、转换、
  FieldSystem_SaveTVSegment 0x0206C638(参数 2/10)。
  (a) 改动最小。
- 显示:改节目表指针 0x020EF67C 指向包装函数最干净
  (无跳板)。包装内需拿到 segment 才能转换:按美版结构体
  segment = *(TVEpisode**)(episode+0x14) 的 details 再 +8
  (TVSegmentInstance.segment 偏移)[推测,日版偏移未单独验证],
  或调原函数同款 BLX 0x02245698 取 segment[中置信度:
  overlay006 在播放时必然已加载,但地址依赖 overlay 加载基址]。
  转换方式:备份昵称→日文物种名换中文名→调原函数→恢复日文名,
  避免污染存档中的 segment;或重实现 LoadMessage
  (SetTemplateTrainerName 0x0206C698 / SetTemplatePokemonSpecies
  0x0206C73C / SetTemplate 0x0206C65C,昵称用栈上副本转换后传入,
  返回值 RandMod(5)+0x11 需 LCRNG 地址,未定位)。
  优先"备份-转换-原函数-恢复"。

## 5. 冒险记录在线事件

签名:

```c
void *JournalEntry_CreateEventGotPokemonFromTrade(u16 *otName, u8 otGender,
                                                  u16 *pokemonName, u8 pokemonGender, enum HeapID heapID);
void *JournalEntry_CreateEventGotPokemonGTS(同上);
static void JournalEntry_GetOnlineEventTrade(u8 *onlineEvent,
                                             JournalEntryOnlineEvent *journalEntryOnlineEvent);
```

结构体偏移[查证]:

- JournalEntryOnlineEvent(RAM 展开形,总长 0x3A):
  eventType +0x00、位域字节 +0x01(result 低 4 位、unused1 bit4、
  unused2 bit5、unused3 高 2 位)、playerName1 +0x02(u16[8])、
  playerName2 +0x12(u16[8])、**pokemonName +0x22**(u16[12])。
  无物种字段。
- 存档打包形 onlineEvent[42]:eventType +0x00、位域 +0x01
  (trade 形:unused1<<2 | unused3)、playerName1 +0x02、
  **pokemonName +0x12**(u16[12])。
- JournalEntry 总长 0x70,onlineEvents 在 +0x1C,每项 42 字节。

证据链:

- 辅助函数:JournalEntry_CreateOnlineEvent 0x0202BB24
  (Heap_Alloc(heapID, **0x3A**)→memset 0,0x3A;全 arm9
  Heap_Alloc 调用中 r1=0x3A 的唯一命中)、
  JournalEntry_StringCopy 0x0202BB3C(先填 0xFFFF 再拷至
  EOS 或长度上限)。
- 创建函数群按事件类型常量顺序排列,与 journal.c 一致:
  SingleBattle 0x0202BB74(类型 1)、DoubleBattle 0x0202BBB4(2)、
  MultiBattle 0x0202BBF4(3)、MixSingleBattle 0x0202BC54(4)、
  GreetedInUnionRoom 0x0202BC94(6)、
  **GotPokemonFromTrade 0x0202BCC4(7)**、DrewPictures
  0x0202BD10(8)、UnionBattle 0x0202BD1C(11)、MixedRecords
  0x0202BD5C(12)、PlacedInContest 0x0202BD68(13)、
  MadePoffins 0x0202BD88(14)、**GotPokemonGTS 0x0202BD94(15)**、
  BattleRoom 0x0202BDE0(16)、Misc 0x0202BDEC、
  Interaction 0x0202BDF8、PlazaMinigame 0x0202BE28、
  GetData 0x0202BE4C。类型值与 generated/journal_online_events.txt
  顺序一致(FromTrade=7、GTS=15)。
- 两个目标函数本体同构:eventType 写 7/15、unused1=otGender
  (位域 bit4)、unused3=pokemonGender(高 2 位)、
  StringCopy(otName, event+2, 8)、
  StringCopy(pokemonName, event+0x22, 12),返回 event;
  heapID 从栈上第 5 参取。arm9 内无调用点,与美版调用者在
  交换/GTS overlay 一致[推测]。
- 显示解包:JournalEntry_GetOnlineEvent 0x0202BF78
  (循环 2 项、每项 memset 0x3A、按 eventType 跳转表分发,
  上限 0x1D=29)内唯一调用点 0x0202BFF4 指向
  **0x0202C0F4**;本体:eventType=[online]、
  unused1=(online[1]>>2)&1、unused3=online[1]&3、
  StringCopy(online+2, dest+2, 8)、
  StringCopy(online+0x12, dest+0x22, 12)。相邻顺序:
  GetOnlineEventBattle 0x0202C060、Interaction 0x0202C0D0
  (尾调用 StringCopy)、Trade 0x0202C0F4、Misc 0x0202C14C、
  Minigame 0x0202C154,与 journal.c 一致。
  该函数同时处理 FriendTrade(类型 9)事件[查证,美版分发
  switch;日版跳转表未逐项解码,推测相同]。

改法建议:无物种,只能反查名表(原型已有
NameDisplay_ConvertForStorageNoSpecies /
ConvertForDisplayNoSpecies)。

- 写:两个创建函数入口钩子调原函数后,对返回 event 的
  pokemonName(+0x22)做中文物种名→日文名反查转换。
  不要改入参 pokemonName 缓冲区(调用者所有)。r3 活入参
  且有栈参,跳板需 12 字节版,包装签名含第 5 参转发。
- 显示:GetOnlineEventTrade 入口钩子调原函数后,对 dest
  (r1)的 pokemonName(+0x22)做日文物种名→中文名反查转换。
  dest 是 GetData 的 RAM 副本,改之不污染存档。
- 歧义:真昵称恰等于某物种名时按无昵称处理(DESIGN.md 已接受);
  反查范围含蛋/坏蛋名时注意 12 字字段与 11 字名表的长度差,
  转换须保留 EOS 填充为 0xFFFF 的原有格式[未验证]。

## 未验证项

1. 全部地址未经实机/模拟器验证;overlay 调用点
   (名人堂 PC 读取、Journal 创建)未在 overlay 二进制中核对。
2. TV 显示包装取 segment 的两条路径(episode+0x14→details+8
   偏移推导、BLX 0x02245698 overlay 地址)均未实机验证。
3. 对战塔/相册还原真昵称被读钩子覆盖的风险为美版源码推导,
   缓解方案(117/119 写钩子置 hasNickname)未评估影响面。
4. 各包装函数的栈参转发、12 字节跳板重放未做构建验证。
