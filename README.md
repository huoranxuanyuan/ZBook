# ZBook 电子书转换器

ZBook 是一款 Windows 桌面工具，可以把小说整理成带目录的电子书，也可以把多篇漫画合订成册。小说默认导出流式 **EPUB 3**，漫画使用固定版式 **EPUB 3**。旧设备可以选择 **MOBI**。

**[下载 ZBook 1.0.1 · Windows x64 便携版](https://github.com/huoranxuanyuan/ZBook/releases/download/v1.0.1/ZBook-1.0.1-Windows-x64.zip)**　[更新说明与校验文件](https://github.com/huoranxuanyuan/ZBook/releases/tag/v1.0.1)

在 64 位 Windows 10 或 11 上解压，双击 `ZBook.exe` 即可使用。导入书籍或漫画，在右下角选择格式，点击「开始转换」。成品默认保存在程序旁边，点左下角的「保存到」可以更换目录。同名文件会自动编号。

![ZBook 小说工作区，左侧为书单，中间为章节目录，右侧为选中章节的正文预览](src/assets/screenshots/novel-workspace.png)

## 整理小说

- **导入书籍**　支持 TXT、Word（DOC、DOCX、RTF）、文字型 PDF，以及未加密的 EPUB 和 MOBI。导入后自动识别书名、作者、卷和章。按 F2 可以修改书名和作者。
- **核对目录**　在「检查」里点「核对」，逐项查看跳号、重复和回退。比如第 44 章后面是第 50 章，下一章又是第 46 章，可以对照正文，把第 50 章改为第 45 章。误分的正文可以并回上一章。确有缺章时，可以补入单章 TXT，也可以保留原文。修改仅用于本次转换。
- **批量找封面**　点「搜索全部小说封面」处理书单里的小说。只搜当前一本或勾选的几本，用按钮右侧的箭头。转换时默认联网补齐缺失封面，可在「设置 → 封面与联网」关闭。搜索使用书名和作者，正文保留在本机。

**EPUB 与 MOBI 互转**　直接从「导入书籍」打开电子书，选择目标格式。程序优先从旧版 ZBook 生成的 MOBI 中提取原始 EPUB 3。转换其他 MOBI 或升级 EPUB 2 时，需要在默认位置安装 [Calibre](https://calibre-ebook.com/download_windows)。建议转换后核对目录和排版。ZBook 不移除 DRM。

## 整理漫画

点「导入漫画」选择图片文件夹或压缩包，可以分别成书，也可以合订。下图把三个文件夹合为一本，每个文件夹对应目录中的一篇。点「分篇排序」可拖动调整篇序。

![漫画合订预览，三个分篇共七页，可更换封面和翻页方向](src/assets/screenshots/comic-workspace.png)

示例取自 Winsor McCay 的公版漫画《梦乡中的小尼莫》[1905 年 10 月 15 日首期](https://commons.wikimedia.org/wiki/File:Little_Nemo_1905-10-15.jpg)。

- **选页和翻页**　图片按文件名中的数字排序，每张一页。默认用第 1 页作封面。选中任意一页，点「设此页为封面」即可更换。横向封面可单独截取左半页或右半页，正文保留整页。支持从左向右和从右向左翻页，实际效果取决于阅读器。
- **设备预设**　在「设置 → 设备与漫画」中选择文石、Kindle 或 Kobo 的屏幕尺寸，按比例缩小大图。选择原始尺寸会尽量保留兼容的 JPEG 和 PNG 原图。

### EH 与 EhViewer 封面

直接点 **「搜索全部漫画封面」**。带画廊编号、作者标签或 EhViewer 信息的漫画优先搜索 EH（E-Hentai）。普通漫画先查 MangaDex、Bangumi 和 Jikan，缺少准确结果时再查 EH。

没有 EhViewer 信息也能搜索。ZBook 会从文件夹或压缩包名称提取画廊编号和作品名，去掉展会编号、作者标签、翻译组和特典等附加信息。搜索不会改动书名或文件名。EH 收到编号或作品名，作者用于本机核对，漫画页留在本机。

![在 EH 搜索对话框已自动填入作品名和作者，也可以输入画廊编号](src/assets/screenshots/eh-search.png)

- 匹配明确时自动应用封面。版本或作者不确定时，打开「检查 → 选择封面」核对候选图。已指定的图片或封面页会保留。
- 要调整关键词，点搜索按钮右侧的箭头，选择「在 EH 搜索」。有 EhViewer 本地缩略图时，也可用「提取内附封面」离线选图。
- 部分网络访问 EH 需要代理。ZBook 沿用 Windows 系统代理或 `HTTP_PROXY`、`HTTPS_PROXY` 环境变量。批量搜索可随时停止。EH 各类请求共用至少 5 秒的间隔，其他同站请求至少间隔 2.5 秒。遇到限流或验证，本次运行会暂停访问相应站点。

<details>
<summary>导入格式、合订方式和容量限制</summary>

- 书籍和漫画可拖到同一书单。每批最多 50 本书和 250 本漫画。书籍合计上限 512 MB，其中普通文档每本不超过 64 MB。
- 图片支持 JPEG、PNG、WebP、BMP 和 GIF 首帧。每本漫画最多 5000 页、3 GB，单张图片最多 48 MB、4000 万像素。
- ZIP 和 CBZ 可直接读取。RAR、CBR、7Z、CB7、TAR、CBT、TAR.GZ、TAR.BZ2、TAR.XZ 依赖 Windows 压缩包组件。组件不可用、加密或分卷时，请先解压。
- 「图片文件夹 · 分别成书」支持 Ctrl 多选或 Shift 连选。「合订文件夹为一本」可选择上级目录，按含图目录分篇，也可只选其中几个文件夹。「合订多个压缩包为一本」将每个包作为一篇。
- 「导入书籍 → 文件名格式」可指定书名和作者的排列顺序，各模式都会尝试识别作者。「导入漫画 → 文件夹与压缩包命名」可设置书名、作者和分篇名称的读取方式。
- 分章规则、设备和方向保存后用于新导入的作品。要更新已有作品，请选中后点「重新识别」。

</details>

<details>
<summary>批量转换和保存位置</summary>

- 「检查 → 补齐全部封面」可以同时处理小说和漫画。已选图片、指定封面页、内嵌封面和指定文字封面会保留。
- 点击「保存到」可打开目录、更换位置或恢复程序目录。悬停可查看完整路径。导入时如发现同名、同格式成品，可选「从列表移除」或「留在列表」。「移除选中」和「清空列表」仅影响书单。
- 桌面端每次导出一种格式。转换成功后会自动取消勾选，导出另一种格式时请重新勾选。旧整理记录可按 Ctrl+Shift+O 打开。
- 命令行使用 `--merge-folders` 合订目录，`--merge-archives` 合订压缩包，`--formats epub mobi` 同时导出两种格式。命令行联网补封面需要显式启用。

</details>

## 更新 ZBook

从 1.0.0 升级，请下载并解压上方的便携版。从 1.0.1 起，可在「设置 → 更新与高级」点「检查更新」。发现新版本后，完成当前书单，再点「下载并重启」。

程序会核验发布签名、压缩包和可执行文件，在原位置更新并重新打开。请保留 `ZBook.exe` 文件名，确保程序目录可写。旧程序保存在旁边的 `.zbook-update-…/previous.exe`，启动报错时会尝试自动恢复。

<details>
<summary>从源码运行和打包</summary>

在 Windows x64 安装带 Tcl/Tk 的 Python 3.14.10，然后在项目目录运行以下命令。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -r tools/requirements.txt
.\.venv\Scripts\python src/app.py
```

需要打包成独立的 Windows 程序时，再运行以下命令。

```powershell
.\.venv\Scripts\python -m pip install -r tools/requirements-build.txt
.\.venv\Scripts\python -m pip download --only-binary=:all: --no-deps -r tools/requirements-build.txt -d .wheels
.\.venv\Scripts\python tools/build_release.py --dist-dir release-output
```

</details>

作者 huoranxuanyuan。[项目许可](LICENSE) · [第三方组件](licenses/THIRD_PARTY_NOTICES.md)
