# 维护设计与技术文档

在仓库根目录用 Python 3.10 或更高版本运行。构建只使用标准库，无需联网。

```sh
python3 handbook/build.py
python3 handbook/build.py --check
```

第一条命令生成 `docs/index.html`，可以直接用浏览器打开。第二条只校验输入和生成结果。提交时一并更新源文件、引用的图片和生成的网页。

## 修改章节

- 在 `pages/<id>.html` 编辑正文片段。用 `<h2>` 或 `<h3>` 分节，页面标题和导语由模板添加。用 `<a href="#/workspace">任务总览</a>` 跳转到其他章节。
- 在 `catalog.json` 维护阅读顺序、分类 `mode`、分组 `group`、标题 `title`、导语 `lead` 和关联章节 `related`。新增章节时复制一个目录项，设置唯一的小写短横线 ID，并创建同名正文。分类使用 `guides`、`architecture` 或 `reference`。
- 正文采用 XML 可解析的 HTML。闭合所有标签，属性用双引号，示例中的 `&` 和 `<` 分别写作 `&amp;` 和 `&lt;`。正文只接受常用排版元素和内联 SVG，脚本和导航逻辑集中在 `shell.html`。
- 插图沿用现有 `figure` 结构，给出唯一图号、标题、SVG 的 `aria-label` 和图注。保留模板中的图表来源和完整 MIT 声明。使用截图时，先确认授权、隐私和发布清单，将公开 PNG 放在 `docs/assets/`。在 SVG 中用 `<image width="…" height="…" href="assets/文件名.png"/>` 引用原始像素尺寸，文件名使用英文字母、数字、下划线或短横线。可参考 `pages/workspace.html`。
- 修改模板后保留正文插槽和仓库入口，检查深浅主题、手机导航、搜索和图片放大。

## 同步源码

更新通用技能后，用项目的 Python 环境运行 `apps/marketing/.venv/bin/python -B tools/skills.py`，再按 `docs/skills.md` 的顺序更新 `pages/catalog-*.html` 各表的名称和技能标识。移动实现文件后，同步修改 `pages/system-map.html` 表格第二列，路径从 `apps/marketing/` 开始计算。

在项目仓库中，构建和 `--check` 都会比对技能目录、各项 `SKILL.md`、系统地图中的实现文件和正文引用的文档。仅复制 `handbook/` 与 `docs/assets/` 作独立预览时，跳过源码核对。

## 导出离线版

```sh
python3 handbook/build.py --offline ../设计与技术文档.html --json ../content.json
python3 handbook/build.py --check --offline ../设计与技术文档.html --json ../content.json
```

两个导出选项可独立使用。网页通过相对路径读取图片，离线 HTML 内嵌正文引用的 PNG，合并 JSON 供其他工具读取。导出文件无需提交。加上 `--check` 会同时核对网页和指定的导出文件，全程只读。
