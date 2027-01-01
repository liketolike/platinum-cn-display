# 白金显示层补丁第三阶段子任务 C:构建集成与工具链报告

日期:2027-01-01。状态:**未产出 `Patch-Pt.xzp`,未完成 Xzonn 原样构建,
未实机验证。** 下文逐项标注 [查证] / [推测] / [未验证]。

## 结论先行

1. [查证] 已浅克隆 Xzonn 仓库到 `build/xzonn`(提交
   `54a3ab66bd9cf328b873e0d4b73a0739bc7ab64f`,2026-12-31),
   并以纯文本方式读完任务指定的全部构建文件及拼音 overlay 的
   Makefile/linker/loader、CI 配置、文本导入脚本。
2. [查证] **构建被安全检查阻断**:克隆结果触发了执行风险检查,
   按系统安全通知,不得运行该仓库的构建脚本/Makefile、不得在其
   目录内跑 git/包管理命令,除非用户明确批准继续。因此本阶段
   没有执行原样构建,也没有把模块接入后构建;这不是构建失败,
   是未获准执行。需要用户明确批准后才能继续(见文末)。
3. [查证] 即使获准,本机当前也缺三样东西:devkitARM(含
   libnds/calico)、仓库锁定的 Python 依赖、字库构建所需的
   Windows 系统字体(或预构建字库)。本机无 docker/podman,
   用不了 CI 的容器镜像。
4. [查证] 静态阅读发现 BUILD.md 的接入设想有两处不成立,必须改:
   - 把模块对象加进补丁对象列表、在补丁 linker 脚本里加
     `.name_display_code` 段,**不会**被拼进 arm9:拼接脚本只处理
     名字含 `_patch_` 的段,且按段名前缀决定目标文件
     (arm9 或某个 overlay);不符合命名的段被静默忽略。
   - arena 划拨**不需要手动改**:拼音 overlay 的安装逻辑已经把
     arena-low 指针上移到 overlay 末端(16 字节对齐)。模块若
     并入拼音 overlay 同一个 ELF,体积自动计入,arena 与 overlay
     表项自动更新;手动再上移反而会双重划拨。
5. [查证] 推荐接入方式(详见下):模块 C/汇编并入拼音 overlay
   (仅 Pt 构建),两个入口跳板由二进制拼接脚本按 overlay ELF
   中的钩子符号地址写入 arm9,并校验被覆盖的原始 8 字节。
6. [查证] 本机 clang+lld 对自有原型做了目标文件+链接级测试并
   通过(占位基址,非最终地址):模块 `.name_display` 段 7292
   字节(code 约 1340 + 日文名表 5952),`.bss` 8 字节,两个
   跳板段各 8 字节且反汇编正确。产物在 `dist/`。

## Xzonn 白金构建流程(静态阅读)[查证]

入口是仓库根 Makefile 包含的 Gen4 规则文件;白金目标最终产出
`out/Patch-Pt.xzp`。依赖链大致分四路,最后打包:

- **文本**:合并脚本把 `texts/Pt/zh_Hans/*.json` 按文件编号合并成
  中间文本;导入脚本按码表编码后写回原始消息归档
  `msgdata/pl_msg.narc` 的对应子文件。物种名是 408 号,
  游戏内交换预设昵称是 369 号。
- **字库**:由系统字体(宋体与 MS Gothic 的 ttc)经 PIL 渲染生成,
  重打包 `graphic/pl_font.narc`。CI 把这一步放在 Windows 上做,
  Linux 全量构建时用预构建字库开关跳过;本机是 Linux 且无这两款
  字体,这是独立于工具链的阻断点[查证:字体名写死在字体公共
  脚本里,规则文件在解析期就会调用它取字体路径,除非设置预构建
  开关]。
- **代码补丁**:`asm/Pt/Makefile` 只是把源码目录指向 `asm/DP`
  并包含其 Makefile;用 devkitARM 的 ARM GCC 以 Thumb/ARMv5TE
  编译固定的一组补丁对象,`symbols_Pt.x` 给出各补丁段的绝对
  RAM 地址,预处理过的 linker 脚本把每个段放到指定地址,链成
  `patches.elf`。拼接脚本遍历该 ELF,只取名字含 `_patch_` 的段,
  按前缀写入 arm9 主段或对应 overlay(白金:状态 16、搜索 62、
  菜单 88、GTS 94、朋友公园 97),段地址超出目标文件长度时
  会以零填充扩展目标数据——所以把 arena 区的模块段塞进
  patches.elf 会把 arm9 数据撑大到 arena 地址,不可取。
- **拼音 overlay**:独立子构建,产物是 overlay 0 的 ELF/bin 与
  loader ELF/bin。白金 overlay 基址 0x0226FFC0,loader 放在
  arm9 的 0x020F8834 零区(拼接脚本强制 loader ≤0x12C 字节且
  目标全零);拼接脚本把 overlay 60 的静态初始化范围改指向
  loader,loader 首次运行时加载 overlay 0 并调用原初始化函数;
  同时把 arm9 内偏移 0xC27AC 处的 arena-low 指针改写为
  overlay 基址加其总大小(含 bss)后 16 字节对齐,并重写
  overlay 表中 0 号表项(地址、文件大小、bss 大小、初始化
  函数范围)。另有若干命名界面调用点被改写为跳到 overlay 内
  函数,改写前逐个校验原始指令。
- **其他资源**:横幅、贴图归档、eoo 数据、utility 文件等从
  `original_files` 与 `files/` 生成;简易会话词语按拼音排序
  回写 arm9 词表(用到 408 等文本库)。
- **打包**:`.xzp` 本质是 `out/Pt/` 目录树的 zip(补丁文件集:
  arm9.bin、overarm9.bin、各 overlay、data/ 下归档、横幅、
  metadata.json、md5.txt、README、symbols.txt 等),由
  NitroPatcher 应用到用户自己的日版 ROM 上。

### 是否需要原版 ROM [查证]

不需要完整 ROM 文件。仓库 `original_files/Pt/` 已包含从日版
ROM 抽出的构建输入:`Pt/` 下有 arm9.bin、overarm9.bin、
5 个被打补丁的 overlay、banner.bin、metadata.json、md5.txt
(目标 ROM 的 MD5 清单,含日版原版与汉化版各版本)、README、
pms_aikotoba.bin;`data/` 下有消息/字库等十余个原始归档。
构建全程只读这些抽出文件,产出补丁包;不分发 ROM 的要求与
现有流程天然一致。注意这些抽出文件本身是原版游戏数据,
产物 `.xzp` 里包含改写后的 arm9/overlay/归档,分发时沿用
Xzonn 的补丁分发方式即可,不要另行打包 ROM。

## 接入点设计(修正 BUILD.md)

### 模块本体:并入拼音 overlay(推荐)[查证机制 / 未验证实机]

- 把 `name_display.c`、`hooks.S`、`jp_species_names.h` 放进
  拼音 overlay 的源码目录,并在该 Makefile 里**仅当 GAME=Pt**
  时加入对象列表(该 Makefile 与 DP/HGSS 共用,无条件加入会
  让其他游戏因缺符号链接失败)。
- overlay 的 linker 脚本按 `src/*.o` 的 `.text*` / `.rodata*` /
  `.bss*` 收段,其余全部丢弃。因此:
  - `hooks.S` 里重放包装所在的 `.name_display_code` 段必须改名
    为 `.text.*`(如 `.text.name_display_replay`),否则会被丢弃;
    段首那个占位 `.word 0` 可去掉。
  - 两个跳板段 `.name_display_*_trampoline` 在 overlay 构建里
    同样会被丢弃——这正是想要的,跳板不走 overlay(见下)。
  - C 代码的函数段、名表 rodata、8 字节 bss 都能被现有规则
    收进;模块体积自动计入 overlay 总大小,arena-low 与
    overlay 表项由现有安装逻辑自动更新,**不改 arena 划拨代码**。
- 被调用的四个游戏函数地址加进拼音模块的白金符号文件
  (`asm/pinyin_keyboard/common/symbols_Pt.ld`),Thumb 地址带
  `|1`:`MessageLoader_GetSpeciesName` 0x0200B1B4、
  `String_CopyChars` 0x0202391C、`String_ToChars` 0x020239E4、
  `CharCode_Compare` 0x0200220C。`symbols_Pt.x` 是 patches.elf
  专用的,模块并入 overlay 后不需要动它。
- 加载时机与拼音模块相同:overlay 60 静态初始化时由 loader
  加载并常驻。DESIGN.md 的未验证风险不变——若标题/继续画面
  在此之前调用被钩函数,跳板会跳进未加载内存[未验证]。

### 入口跳板:拼接脚本写入(推荐)[查证机制 / 未验证实机]

两个跳板要写到 arm9 的 0x02073E58 / 0x02074560,目标是
overlay 内的 `NameDisplay_GetValue` / `NameDisplay_SetValue`,
其地址只有 overlay 链接完才知道。现有流程里 patches.elf 与
overlay ELF 之间没有符号传递通道。可选方案:

- **A(推荐)**:在二进制拼接脚本里,安装完拼音 overlay 后,
  从 overlay ELF 符号表读两个钩子地址(脚本已有读 ELF 符号的
  现成代码),把 8 字节跳板(ldr r3,[pc]; bx r3; .word 钩子|1)
  写进 arm9 对应偏移;写入前校验原始 8 字节与 ADDRESSES.md
  记录一致,不一致直接报错中止——与现有拼音调用点改写的
  校验风格一致。改动集中在一个脚本函数,不动 Makefile 依赖图。
- B:让 patches.elf 依赖 overlay ELF,构建时抽符号生成地址文件
  再链跳板段(段名须为 `.arm9_patch_*` 才会被拼接)。要改
  Gen4 规则文件的依赖关系,且补丁构建与键盘构建耦合。
- C:模块独立成第二个 arena 模块、固定基址。需要自己改
  arena 划拨与 overlay 表、处理 bss 清零与加载,重复拼音
  模块已解决的问题,不推荐。

### 文本 369 只跳过 [查证机制]

现有合并脚本只有两种模式:正常模式全中文;日文名模式
(环境变量开关)跳过一组文件,白金是 369 与 408 两个,产物
是单独的日文名消息归档补丁包。导入脚本只重写中间文本里
出现的编号,未出现的子文件在归档中保持原样——所以"跳过"
即保持日文原文,机制现成。我们的需求是第三种组合:408 中文、
369 日文。实现:给合并脚本加一个独立开关(或把跳过集合改成
可配置),正常构建时仅对 Pt-369 跳过;Gen4 规则文件里生成
中间文本的那条规则带上该开关。注意中间文本是一次为
DP/Pt/HGSS 三组一起生成的,开关只影响 Pt-369 一项,其余
不受影响;日文名模式与 Patches-J 流程保持原样。简易会话
排序用到 408,不涉及 369,不受影响。

### 其他注意 [查证]

- 根 Makefile 默认用 git 读版本号,CI 通过环境变量注入提交
  号;本地构建可同样注入,避免依赖 git 状态。
- Python 依赖是锁定的:`construct`、`keystone-engine`、
  `ndspy-xzonn`(Xzonn 的 ndspy 分叉)、`nitrogfx-py`(git
  依赖)、`Pillow`、`pyelftools`、`pyicu-wheels`。本机只有
  ndspy 4.2.0 与 Pillow 10.2.0,其余缺失;版本不符的 ndspy
  可能与拼接脚本用的 API 不兼容[推测]。
- 代码补丁与拼音 overlay 都要求环境变量指向 devkitARM,
  且 include/lib 路径写死为其同级目录下的 libnds 与 calico;
  只装一个 ARM GCC 不够。

## 工具链现状 [查证]

本机:Ubuntu 24.04 x86_64;clang/lld 23.1.8(含 ARM 目标与
llvm-nm/objdump/readelf/size);host gcc、make、git、python
3.12.3;**无** arm-none-eabi-gcc、**无** devkitARM
(`/opt/devkitpro` 不存在)、无 docker/podman。apt 包列表
为空(查不到 gcc-arm-none-eabi 候选),且 Ubuntu 的
gcc-arm-none-eabi 本来就不是 devkitARM(没有 libnds/calico),
装了也满足不了构建的路径假设。

官方途径[查证,devkitPro 官网 wiki]:Debian 系有官方 apt
仓库,先装 devkitPro 的 pacman,再用它装 devkitARM 与 NDS
开发库;CI 则用 Xzonn 的 devkitARM 容器镜像
`xzonn/devkitarm:20250824` 并在 Windows 上预构建字库。
本阶段未执行安装:一是构建执行本身被安全检查阻断,装了也
不能跑;二是安装脚本要以 root 改系统 apt 源,应在用户批准
继续构建时一并决定。批准后建议顺序:官方 apt 途径装
devkitPro pacman → 装 NDS 开发包组(devkitARM+libnds+calico,
具体包组名以当时仓库为准)→ 隔离 venv 装锁定 Python 依赖 →
解决字库(预构建字库或在 Windows 上生成)→ 原样构建白金
验证基线 → 再接入模块。

### clang+lld 替代的差异与风险 [查证 + 推测]

- [查证] clang 不接受 GCC 的 `-mthumb-interwork`,lld 不接受
  GNU ld 的 `--use-blx`(本阶段实测报错)。这两处都是构建
  脚本写死的选项,换工具链必须改脚本。
- [查证] 自有模块本身 clang 可编译、lld 可链接,未定义符号
  只有预期的 6 个(两个重放包装由 hooks.S 提供,四个游戏
  函数靠符号文件),没有 memcpy/memset 等 libc 依赖——模块
  单独看对工具链不挑。
- [推测] 全量构建换 clang 的风险在别处:拼音 overlay 链接
  libnds/calico 的预编译库(用 devkitARM GCC 编的),其 linker
  脚本逐个点名库内目标文件与段名,clang/lld 的段处理、
  BLX 生成、Thumb/ARM 互跳 veneer 行为与 GNU ld 不完全
  一致;代码补丁的 `-Werror` 也可能被 clang 的不同警告触发。
  结论:clang 只适合做模块级语法/体积验证,正式构建用
  devkitARM,不要为省安装步骤 fork 整个构建系统。

## 本阶段实际执行记录

| 步骤 | 结果 |
|---|---|
| 浅克隆 Xzonn 仓库到 `build/xzonn` | 成功,提交 54a3ab6(2026-12-31),约 269MB |
| 纯文本阅读指定构建文件 | 成功(根 Makefile、Gen4 规则、Pt/DP Makefile、补丁 linker 脚本、symbols_Pt.x、二进制拼接、消息合并/导入、打包、拼音 overlay/loader Makefile+linker+符号、CI 配置) |
| 原样构建白金补丁 | **未执行**:克隆内容触发执行风险检查,按系统通知须用户批准后才能运行其脚本;且本机缺 devkitARM/Python 依赖/字库字体,现在跑也会在工具链检查处失败[推测:补丁与键盘 Makefile 都会因 DEVKITARM 未设置直接报错,字库字体路径解析也会失败] |
| 接入模块后构建 | 未执行,同上;接入设计见上文,尚未改 `build/xzonn` 内任何文件 |
| clang 编译原型(带 GCC 选项) | 失败:`-mthumb-interwork` 不被 clang 接受,lld 不接受 `--use-blx` |
| clang 编译+lld 链接原型(去掉上述选项) | 成功:占位基址 0x02280000,模块段 7292 字节,bss 8 字节,两跳板各 8 字节,反汇编与预期一致(ldr/bx/钩子地址\|1) |

clang 测试用的是 `build/scratch/` 下的极简 ndstypes 桩头文件
与链接脚本,仅为体积/链接验证;正式构建用 libnds 的头文件。
产物:`dist/name_display_link_test.elf`
(sha256 97404c306d0a843cf4758295d214c2b9529c7f7c822ec3f99b1a4c0ac1255e4a)。
它不是补丁,不能打到 ROM 上。`dist/` 里没有 `.xzp`——没有
假装构建成功。

## 未验证项与下一步

未验证:原样构建能否在本机跑通;接入后 overlay 体积与
arena 上移量;loader 实际大小与 0x020F8834 零区剩余空间
(若将来要加 stub);模块加载时机;全部实机行为。

需要用户批准后才能继续的事项:

1. 运行克隆下来的 Xzonn 构建脚本(安全检查要求明确批准)。
2. 以 root 安装 devkitPro 官方 apt 源与 devkitARM/NDS 库,
   并在 venv 中安装仓库锁定的 Python 依赖。
3. 字库方案:提供预构建字库、在 Windows 上生成,或接受
   本地字体替代(字形会与官方补丁不同,不推荐)。

批准后执行顺序:装工具链与依赖 → 原样构建 `Patch-Pt.xzp`
并记录基线(overlay 大小、loader 大小、arena 值、各文件
哈希)→ 按上文接入(overlay 并入模块、拼接脚本写跳板、
369 跳过)→ 重构建并核对:跳板字节与原始字节校验、369
子文件与原版一致、408 为中文、overlay 表与 arena-low
数值、`.xzp` 内容清单 → 交 K 在 melonDS 按 DESIGN.md
清单验证(先备份存档)。
