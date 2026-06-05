<p align="center">
  <img src="docs/readme-hero.svg" alt="cnblogs-markdown-publisher" width="100%">
</p>

<h1 align="center">cnblogs-markdown-publisher</h1>

<p align="center">
  一个用于博客园的 Markdown 图片处理与文章发布工具，支持命令行和 Electron 桌面界面。
</p>

<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="Platform Windows" src="https://img.shields.io/badge/Platform-Windows-0078D4?style=flat-square&logo=windows&logoColor=white">
  <img alt="Desktop Electron" src="https://img.shields.io/badge/Desktop-Electron-47848F?style=flat-square&logo=electron&logoColor=white">
  <img alt="Markdown Publisher" src="https://img.shields.io/badge/Markdown-Publisher-111827?style=flat-square&logo=markdown&logoColor=white">
</p>

## 它能做什么

`cnblogs-markdown-publisher` 面向经常用 Markdown 写博客园文章的场景：它会整理本地图片、上传图片资源、替换 Markdown 中的图片链接，并把内容发布为博客园随笔或文章。你可以用命令行跑批处理，也可以打开桌面界面拖拽文件后一键发布。

## 功能亮点

- Markdown 本地图片提取、复制、上传和链接替换。
- 支持发布博客园随笔和文章，可新建草稿、直接发布或更新已有内容。
- 支持分类、标签、摘要、题图 URL、URL Slug、访问权限、评论、置顶等发布选项。
- Electron 桌面界面支持拖拽 Markdown、一键上传、处理日志、远程分类/标签读取。
- 自动将 `.webp` 转换为 `.png`，减少博客园图片接口兼容问题。
- 使用 `upload-manifest.json` 记录已上传图片，失败重试时可复用未变化资源。
- 本地 Token 使用 Windows DPAPI 保护，避免明文写入配置文件。

## 快速开始

```powershell
git clone https://github.com/<你的用户名>/cnblogs-markdown-publisher.git
cd cnblogs-markdown-publisher
python -m pip install -e .
```

首次使用先生成本地配置：

```powershell
cnblogs-markdown-publisher set
cnblogs-markdown-publisher set-token
```

处理并发布一篇 Markdown：

```powershell
cnblogs-markdown-publisher proc -f path\to\post.md
cnblogs-markdown-publisher post -f path\to\post.md
```

## 桌面界面

Windows 下可以直接运行一键启动脚本，它会准备 Python 环境、安装 Node 依赖并启动 Electron：

```text
一键启动.bat
```

启动器默认优先使用 `http://127.0.0.1:5174`。如果该端口已被占用，会自动尝试后续端口并把实际地址传给 Electron。

开发模式也可以手动启动：

```powershell
python -m pip install -e .
npm install
npm run dev
```

桌面界面支持拖拽 Markdown 文件。拖入后会在 `upload\<文件名>\` 下生成上传副本，复制本地图片到 `assets`，并把 Markdown 图片和 HTML `<img>` 路径改为副本中的相对路径。同一文件再次拖入会重建资源目录，避免重复图片不断累积。

首次打开桌面界面时，在“设置”里填写博客 ID、用户名、博客园访问令牌后保存即可。这个令牌会同时用于图片上传兜底和随笔/文章发布。

![image-20260605120522512](D:\Tools\cnblogs-markdown-publisher\assets\image-20260605120522512.png)

## CLI 速查

```powershell
cnblogs-markdown-publisher set
cnblogs-markdown-publisher set-token
cnblogs-markdown-publisher proc -f path\to\post.md
cnblogs-markdown-publisher upload -f path\to\image.png
cnblogs-markdown-publisher post -f path\to\post.md
cnblogs-markdown-publisher reset
```

直接发布随笔：

```powershell
cnblogs-markdown-publisher post -f path\to\post.md --publish
```

发布为文章：

```powershell
cnblogs-markdown-publisher post -f path\to\post.md --post-type article --publish
```

更新已有随笔或文章：

```powershell
cnblogs-markdown-publisher post -f path\to\post.md --post-id 123456
```

指定标题、分类和标签：

```powershell
cnblogs-markdown-publisher post -f path\to\post.md -t "标题" --category-ids 1,2 --tags Python,Markdown
```

安装后也可以使用命令入口：

```powershell
cnblogs-markdown-publisher post -f path\to\post.md
```

## 本地文件

工具运行时会生成一些本地状态文件：

| 路径 | 作用 |
| --- | --- |
| `config.json` | 本机博客园配置和加密后的 Token |
| `post-associations.json` | 本地 Markdown 与远程随笔/文章 ID 的关联 |
| `upload/` | 拖拽或处理 Markdown 后生成的上传副本和图片资源 |
| `upload-manifest.json` | 单篇文章副本目录下的图片上传复用清单 |

桌面界面和默认命令行模式会把 `config.json`、`post-associations.json` 放在：

```text
%APPDATA%\cnblogs-markdown-publisher\
```

第一次保存配置时会自动创建这个目录。`upload/` 仍然在当前工作目录生成，方便你查看和复用文章副本。

## 配置与安全

默认配置文件保存在当前 Windows 用户目录：

```text
%APPDATA%\cnblogs-markdown-publisher\config.json
```

配置中的 `AccessToken` 使用 Windows DPAPI 保护，仅当前 Windows 用户可解开。旧版使用 `Password` / `ApiToken` 或 TEA 保存的本地配置会在首次读取时自动迁移到新格式。

如需使用自定义配置文件路径，可以通过 `--config` 指定：

```powershell
cnblogs-markdown-publisher --config D:\path\to\config.json post -f path\to\post.md
```

仓库中的 `config.example.json` 只用于说明字段结构。真实配置请通过下面的命令生成：

```powershell
cnblogs-markdown-publisher set
cnblogs-markdown-publisher set-token
```

不要提交以下本地文件或目录：

- `config.json`
- `post-associations.json`
- `upload/`
- `dist/`
- `build/`
- `.venv/`

这些路径已经写入 `.gitignore`。

## 一键打包

Windows 下运行：

```text
一键打包.bat
```

脚本会安装 Python/Node 依赖、运行测试和类型检查、构建桌面资源，并在 `release\` 下生成可分发目录和 zip：

```text
release\cnblogs-markdown-publisher-版本号-windows-portable\
release\cnblogs-markdown-publisher-版本号-windows-portable.zip
```

产物目录内运行 `start-packaged.bat` 即可启动。首次启动会在产物目录内准备 `.venv` 并安装运行依赖；配置仍读取当前 Windows 用户目录：

```text
%APPDATA%\cnblogs-markdown-publisher\config.json
```

快速本地打包可跳过测试：

```powershell
一键打包.bat --skip-tests
```

## 异常处理

如果博客园返回图片上传额度错误，工具会停止后续图片上传，避免后续任务继续刷失败。若返回文件类型错误，桌面界面或命令行会提示对应文件名；常见原因是 WebP 不被当前接口接受、图片损坏，或扩展名和真实格式不一致，可先转换为 PNG/JPG 后再上传。

## 致谢

本项目参考并重构自 [stulzq/dotnet-cnblogs-tool](https://github.com/stulzq/dotnet-cnblogs-tool)。感谢原项目为博客园 Markdown 图片上传和发布流程提供的思路与实现基础。

## 测试

```powershell
python -m pytest
```
