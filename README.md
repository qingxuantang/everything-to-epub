# 万物书架 · Everything to EPUB

把看到的文章、网页、书籍和文档一键收进自己的本地书库，生成可搜索的索引站和可离线阅读的 EPUB。

**本地所有权**：原件（markdown + 元数据）、索引站、EPUB 都在你自己的机器上，不托管、不绑云服务。
**双出口**：同一份收藏既进索引站（可搜索、可浏览），又按分类生成 EPUB（电纸书、手机、Kindle 离线读）。
**Agent 原生**：这是一个 AI Agent skill，对你的 Agent 说一句话就完成抓取、清洗、归类、生成。

## 试试这样问我

- 把这篇文章收进我的书架：https://example.com/article
- 这个 PDF 帮我做成电子书，归到阅读类
- 我书架里现在都有什么？
- 把技术类的 EPUB 同步到我的坚果云，我在任何设备甚至电纸书上离线读
- 把书架里的书发到我的 Kindle
- 这篇公众号文章存一下，以后离线看

## 能收什么

- 网页链接（正文提取、图片本地化；登录墙/付费墙明确失败，绝不绕墙）
- PDF（文本提取、书签章节；扫描版无文本层明确提示需要 OCR）
- Word docx（标题层级、列表、表格、图片）
- 本地 markdown

## 快速开始

```bash
pip install -r requirements.txt
python3 scripts/everything_to_epub.py init --library ~/my-bookshelf
python3 scripts/everything_to_epub.py add-url https://example.com/article --library ~/my-bookshelf --category 技术
python3 scripts/everything_to_epub.py build-index --library ~/my-bookshelf
python3 scripts/everything_to_epub.py build-epub --library ~/my-bookshelf
```

索引站在 `<书库>/index/index.html`，EPUB 在 `<书库>/epubs/`，一个分类一本。
Kindle 交付：`send-kindle`，需在 `library.json` 配置你的 Kindle 地址与自己的 SMTP，密码走环境变量。

## 在手机/电纸书上读

首次使用时 Agent 会问你主要在哪读，并检测本机已装的云盘（iCloud、OneDrive、坚果云、Dropbox、百度网盘）。确认后，每次生成的 EPUB 会自动放入云盘的「万物书架」文件夹，手机装对应云盘 App 即可读。书库原件留在本地，只有成品 EPUB 进云盘。Kindle 用户走邮箱交付。

## 原则

- 只保存你有权保存的内容，个人收藏与离线阅读用途
- 失败明确报告：抓取失败、正文过薄、图片没本地化，逐项说明，不静默生成残缺收藏
- 同一内容哈希去重，重复收藏只保留一份

## 测试

```bash
python3 -m unittest discover -s tests
```

MIT License
