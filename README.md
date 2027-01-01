# 宝可梦白金 汉化显示层补丁

基于 [Xzonn《宝可梦》第四世代汉化修正补丁](https://github.com/Xzonn/PokemonChineseTranslationRevise)
(白金,日版 ROM)的附加补丁:游戏界面全中文、宝可梦在队伍/盒子/
状态页/战斗等处显示**中文物种名**,但存档里宝可梦的昵称字段保持
**日文物种名**,官方 PKHeX 打开显示日文名,合法性不受影响;
名人堂、电视、冒险记录等记录类系统同样存日文名、显示中文名,
存档换回日文原版看记录不乱码。

状态:**未实机验证**。构建在 GitHub Actions 上完成并做静态校验,
游戏内行为需按 [TESTING.md](TESTING.md) 在 melonDS 上验证后才能
确认可用。先备份存档、用副本存档测试。

## 原理

只钩两个中心函数(BoxPokemon_GetDataInternal /
BoxPokemon_SetDataInternal,日版地址见 ADDRESSES.md):

- 读:没起昵称时按物种编号返回中文物种名显示;真昵称原样显示;
  蛋显示"蛋"。
- 写:生成/孵化/进化等写入昵称字段时写日文物种名;起名界面
  确认中文物种名时存日文名且不标记昵称。
- 记录类系统(名人堂、对战塔 Wi-Fi 队伍、换装相册、电视名字
  鉴定、冒险记录在线事件)在存储/显示边界做中日名转换,
  地址与改法见 RECORD_ADDRESSES.md。
- 模块并入 Xzonn 拼音 overlay 0,arm9 内 stub 保证首次调用前
  加载完成,失败时退化为原版行为(见 LOADING.md)。
- 文本:物种名(408)中文供显示,游戏内交换预设昵称(369)
  保持日文。

## 使用前提

- 原 ROM 为日版白金(MD5 `8271f64f5c7fb299adf937a8be6d8c88`),
  用 NitroPatcher 应用构建产物 `Patch-Pt.xzp`。
- **不要给宝可梦起中文昵称**,不要把主角/劲敌/盒子名改成中文:
  这些不在补丁范围内,存进去官方 PKHeX 会乱码。
- 已在现成汉化版里生成的旧记录无法追溯修复。

## 构建

GitHub Actions 自动构建(见 `.github/workflows/build.yml`):
克隆 Xzonn 仓库(固定 commit)、运行 `tools/integrate.py` 接入
本模块、构建白金补丁、静态校验后上传 artifact。本仓库不包含
ROM 或原始游戏二进制;构建输入来自 Xzonn 仓库。

## 许可证与署名

- 汉化补丁本体与翻译文本:Xzonn 及原汉化组,按
  CC BY-NC-SA 3.0 许可(见 Xzonn 仓库 LICENSE.texts.txt)。
- Xzonn 构建代码:GPLv3(见 Xzonn 仓库 LICENSE.txt)。
- 本仓库的显示层模块代码(src/、tools/)按 GPLv3 发布。
- 宝可梦及相关名称为任天堂/Creatures/GAME FREAK 商标;
  本项目为非官方粉丝补丁,与官方无关,请勿用于商业用途。

## 文档

- [DESIGN.md](DESIGN.md) 设计说明与改动点清单
- [ADDRESSES.md](ADDRESSES.md) 日版函数地址定位证据
- [RECORD_ADDRESSES.md](RECORD_ADDRESSES.md) 记录类地址定位证据
- [LOADING.md](LOADING.md) 加载时机与 stub 设计
- [BUILD_REPORT.md](BUILD_REPORT.md) 构建集成报告
- [TESTING.md](TESTING.md) melonDS 实机验证清单
