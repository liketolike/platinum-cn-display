# 第三阶段审计:补丁实际改动清单(静态)

对照 DESIGN.md 改动点清单逐项核对。构建在 GitHub Actions 上跑,
本审计为静态核对;字节级 diff 由构建日志的 [name-display] 行与
tools/verify_patch.py 输出提供,构建后需人工核对日志。

## 改动清单

文本(构建时):
- 408 物种名:中文(与 Xzonn 现成版一致,供显示)。
- 369 游戏内交换预设昵称:保持日文原文(与现成版不同)。
- 其余文本/字库/图片:与 Xzonn 现成版一致,未动。

代码(overlay 0 内新增模块,约 7.9KB):
- name_display.c 主读/写钩子、record_hooks.c 记录转换、
  hooks.S 魔数+重放+序言、jp_species_names.h 日文名表、
  replay_gen.S 构建时生成的三处重放桩。
- arena-low 随 overlay 体积自动上移(现有 install_keyboard
  机制),堆可用空间减少约 7.9KB,未实机测堆峰值。

arm9 字节改动(全部带原字节/原目标校验,失败中止构建):
- 0x02073E58、0x02074560:8 字节跳板 -> 加载 stub。
- 0x0202DD9C、0x0202BCC4、0x0202BD94:12 字节跳板 -> 记录序言。
- BL 调用点改写 6 处:0x0205256C、0x0204A734、0x02029568、
  0x02029F92、0x0206CEF0、0x0202BFF4 -> 记录包装函数。
- 0x020EF67C:TV 节目表指针 -> 显示包装函数。
- 0x020F8834 零区:loader(拆 LoadOnce、删白金死代码)+ stub,
  合计断言 <=0x12C。
- overlay 表 0 号/60 号、arena-low:沿用 Xzonn 现有改写,
  数值随模块体积变化。

未改动确认(静态):
- 存档格式:未改任何存档结构定义;写入存档的名字字段只经
  写钩子/记录转换,目标是与日文原版逐字节一致。
- 物种数据/种族值/招式数据:未动。
- 宝可梦结构体、加密/校验:未动;钩子在解密后数据上工作。
- 主角/劲敌/盒子名、邮件、简易会话:未动(中文输入仍乱码,
  已在 README/TESTING 提醒)。

## 本地已验证

- integrate.py 锚点 dry-run:全部锚点在 Xzonn 固定 commit
  54a3ab6 上恰好命中一次。
- name_display.c / record_hooks.c / hooks.S / stub.S:
  clang ARMv5TE Thumb 目标文件级编译通过。
- workflow YAML 语法解析通过。
- repo/ 内无 ROM/原始二进制文件(已查)。

## 未验证(需 Actions 构建 + K 实机)

- Actions 构建全流程、loader+stub 实际大小、静态校验输出。
- 全部游戏内行为,见 TESTING.md。

## 2027-01-02 主角/劲敌预设名增量审计

- arm9 字节改动新增 4 处 8 字节跳板:劲敌 getter 0x02027420
  (经 stub 选择子 2)、劲敌 setter 0x0202742C、主角 setter
  0x02025A94、主角对话 0x0200B3D4(后三处直跳 overlay),
  integrate 全部校验原入口字节,verify 全部检查跳板形态。
- stub 152→164 字节(选择子表分发+劲敌回退重实现,魔数只比
  顶字节);loader+stub 构建断言 ≤0x12C 不变。
- 文本:421 保持中文(verify 新增断言),369/408 策略不变。
- 存档格式、物种数据、加密校验未动;setter 非预设名行为与
  原函数一致;TrainerInfo_Name 读取入口未钩,无中文名入库路径。
- 新增文件:src/trainer_name.c、src/preset_names.h(48 对,
  生成表)、tools/gen_preset_names.py。
