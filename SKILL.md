---
name: everything-to-epub
version: 1.2.0
display_name: 万物书架
display_name_en: Everything to EPUB
description: |
  Save any article, webpage, book or document into your own local library
  and turn it into a searchable index site plus EPUB books for offline
  reading on any device, even your e-reader. Local ownership, no hosting:
  markdown originals, index and EPUBs all stay on the user's machine.

  中文触发：收藏这篇文章 / 把这个链接存进书架 / 存成 EPUB / 加入万物书架 /
  把这个 PDF 做成电子书 / 整理我的收藏 / 生成书架索引
  English triggers: save this article, add to my bookshelf, everything to
  epub, turn this into an ebook, collect this page for offline reading
description_zh: 把看到的文章、网页、书籍和文档一键收进自己的本地书库，生成可搜索的索引站和可离线阅读的 EPUB。原件、索引和电子书都在用户自己的机器上，不托管、不绑云服务。
allowed-tools: Bash
examples_zh:
  - 把这篇文章收进我的书架：https://example.com/article
  - 这个 PDF 帮我做成电子书，归到阅读类
  - 把技术类的 EPUB 同步到我的坚果云，我在任何设备甚至电纸书上离线读
examples_en:
  - Save this article to my bookshelf: https://example.com/article
  - Turn this PDF into an ebook under Reading
  - Sync the Tech EPUB to my cloud drive to read offline on any device, even my e-reader
description_en: Save articles, webpages, books and documents into your own local library, with a searchable index site and EPUB books for offline reading. Everything stays on your machine.
---

# 万物书架 · Everything to EPUB

把用户看到的文章、网页、书籍和文档收进本地书库，双出口：可搜索索引站 + 按分类 EPUB。

## 试试这样问我

- 把这篇文章收进我的书架：https://example.com/article
- 这个 PDF 帮我做成电子书，归到阅读类
- 我书架里现在都有什么？
- 把技术类的 EPUB 同步到我的坚果云，我在任何设备甚至电纸书上离线读
- 把书架里的书发到我的 Kindle
- 这篇公众号文章存一下，以后离线看

## 原则

- **本地所有权**：原件（markdown + 元数据）、索引站、EPUB 都在用户机器上，不上传、不托管。
- **只存有权保存的内容**：个人收藏与离线阅读用途；不绕付费墙、不绕登录墙，遇到时明确报告并请用户提供本地文件。
- **失败 loud**：抓取失败、正文为空、图片没本地化，逐项报告已保存什么、没保存什么，不静默生成残缺收藏。
- **去重**：同一内容重复收藏只保留一份，并告知已存在的位置。

## 工作流

1. 首次使用先初始化书库：`python3 scripts/everything_to_epub.py init --library <用户书库路径>`。书库路径由用户定，不擅自选位置。
2. 收藏本地 markdown：`python3 scripts/everything_to_epub.py add-md <文件> --library <书库> [--category 分类]`。
   收藏网页链接：`python3 scripts/everything_to_epub.py add-url <链接> --library <书库> [--category 分类]`。遇到登录墙/反爬/付费墙会明确失败，请用户把页面存成本地文件再收藏，绝不绕墙。
   收藏 PDF / Word：`add-pdf <文件>` / `add-docx <文件>`，参数同上。扫描版 PDF 没有文本层会明确失败并提示需要 OCR。
   生成出口：`build-index --library <书库>` 生成单个自包含 index.html 书目（点书名打开该书 EPUB）；`build-epub --library <书库>` 每本书单独生成一本 EPUB，书名即文件名，分类只是文件夹式的分组，不是书名。未变化的书自动跳过。
   发到 Kindle：`send-kindle --library <书库> [--category 分类]`，需用户先在 library.json 配置 kindle 地址与自己的 SMTP，密码走环境变量不落盘。提醒用户：Send to Kindle 每次发送都是新书，不覆盖旧版。
3. 分类：用户指定优先；未指定时按已有分类归类；新建分类要告知用户。
4. 报告结果：标题、分类、保存路径；图片未本地化等跳过项必须转述给用户。

## 当前版本范围（1.2.0 开发中）

- 已有：书库初始化、markdown/网页/PDF/docx 四类入库、内容哈希去重、图片本地化、可搜索索引站、按分类 EPUB（图片内嵌、目录校验、增量重建）。网页提取过薄、PDF 部分页无文本等警告必须转述给用户。
- Kindle 邮箱交付已实现（用户自有 SMTP 配置，dry-run 可先验证）。未实现的能力不要假装可用，明确告诉用户还在建设中。


## 在手机/电纸书上读（云盘交付，首次引导）

用户没有公网服务器，EPUB 生成在电脑上之后必须有路到阅读设备。首次使用时：

1. 问用户主要在哪读：电脑 / Kindle / 手机 / 安卓电纸书。
2. 手机或电纸书：运行 `detect-cloud` 看本机已装的云盘（iCloud、OneDrive、坚果云、Dropbox、百度网盘）。检测到就向用户确认：「把书放进你的『坚果云/万物书架』文件夹，手机装坚果云 App 就能读，可以吗？」确认后运行 `set-cloud <云盘路径> --name <云盘名>`。之后每次 build-epub 自动把更新的 EPUB 放入该文件夹，云盘客户端负责同步。
3. 没检测到云盘：建议装一个（坚果云免费额度够用），或退回手动传文件（微信文件传输、AirDrop、USB）。
4. Kindle：走 send-kindle 邮箱交付，引导用户找 Kindle 地址并加发件白名单。

话术边界：只能说「已放入云盘同步文件夹，客户端将自动同步」，不能说「已同步到手机」——上传完成与否 skill 确认不了。云盘文件夹消失或写失败时命令会 loud 报错，如实转告用户，不要假装交付成功。

## 交付规则（向用户呈现什么）

只呈现三样：生成的 EPUB 文件（主交付物）、单文件 index.html 书目、文字报告
（存了什么、分类、章节数、失败或警告、云盘交付状态）。
不要把阅读页、markdown 原件、构建中间文件发给用户。云盘交付已配置时，
报告只说已放入同步文件夹，不重复发文件。
