# HTML 规格导入

对本地 HTML / HTM 规格目录做切块、编码探测和带路径行号的检索。默认打包预算仍是 32K 输入 / 约 20K 检索，没有为此提高。

公司或 AIC 文档中心的在线抓取不作为本能力的前置。本机访问 `https://aicdoc.artinchip.com/` 会得到 403。仓库里的样例是合成的公开夹具，用来做离线冒烟；不要把公司 RTL 或内部规格上传到外网。

## 导入本地 HTML 目录

不要覆盖 OpenTitan I2C 索引（`data/index/i2c_chunks.jsonl`），除非你明确要重建 I2C 包。HTML 样例请写到单独的输出文件：

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli data/samples/html \
  --out data/index/html_sample_chunks.jsonl \
  --query "A target pauses a transaction by holding SCL low." --k 8
```

公司规格的本地导出同样处理：把目录作为第一个参数，`--out` 指向仓库外的私有 jsonl（不要覆盖 I2C 索引，也不要把内部规格放进仓库）。然后可以对同一份索引 `--pack`。导入器识别 `.html` / `.htm`（以及同一棵树里的 `.md` 和 Verilog）。需要 `beautifulsoup4`；`lxml` 可选，没有时回退到标准库解析。

仓库合成样例在 `data/samples/html/`：

- `clock_stretching.html`：带 UTF-8 BOM 的正文，含已知条款 *A target pauses a transaction by holding SCL low.*，以及纯标题父节和一张表
- `nack_handling_gb18030.html`：声明 `gb2312`、实际按 GB18030 编码的中文条款（含 `CONTROLLER_EVENTS.NACK`）
- `toc.html`：链接目录页，链接文字里重复了条款短语
- `registers_table.html`：嵌套表格
- `webhelp_topic.html`：合成的帮助中心 / WebHelp 布局（页眉页脚、侧栏目录、作者编辑链接、跳转到正文链接、表格和图片 alt），正文仍是公开的 clock-stretching 条款

## 编码探测

按下面顺序解码，直到严格解码成功：

1. 字节序标记（UTF-8 / UTF-16 / UTF-32 BOM）
2. 文件头部声明的字符集：`<meta charset>`、`http-equiv="Content-Type"`、XML `encoding`
3. 回退：`utf-8`、`gb18030`、`gbk`、`big5`、`utf-16`、`cp1252`，最后才是 `latin-1`

`gb2312` / 同类别名按 `gb18030` 解码（超集，适合中文公司文档）。声明为 `gbk` 时若失败再试 `gb18030`。不再一律按 UTF-8 且 `errors=replace` 读取，避免把 GBK 页读成乱码。

切块的 `extras["encoding"]` 记录实际使用的编码名。

## 结构与目录页

- 按 `h1`–`h6` 切节；标题轨迹与 Markdown 类似（例如 `I2C Target Module > Functional Description > Clock Stretching`）。
- 纯标题父节会被跳过，只保留有正文的子节，避免浪费检索预算。
- 脚本、样式、`nav` / `header` / `footer` / `aside`，以及带导航、侧栏、目录、面包屑、作者“编辑”链接、跳转到正文等类名或对应 `role` 的元素会丢掉；正文和表格会保留。类名里用下划线连接的目录标记（例如 `*_toc`）也会当作页眉页脚处理。表格单元格用 ` | ` 分隔，嵌套表放在单元格里。图片保留 `alt` / `title` 文本。
- 目录页（链接文字占比很高，或文件名像 `toc.html` / `index.html` / `目录.html` 且链接很多）不会按条款切块，只生成一条 `extras.page_kind == "toc"` 的短目录摘要。检索时这类块会大幅降权，避免靠链接文字压过真正的条款，但仍可被搜到。

没有标题、也不是目录页的 HTML，整页作为正文切块，引用覆盖整个文件。

## 行号与引用

每条切块都有 `path:start-end` 引用。行号尽量对应**原始 HTML 源文件**：一节从该节标题标签所在行起，到下一节标题的前一行（最后一节到文件末行）。

限制（请按此理解引用，不要当成摘录行的逐字映射）：

- 行号是源 HTML 的行，不是渲染后的纯文本行。
- 一节超长被拆成多块时，每一块仍然引用**整个父节**的源行范围（`extras.line_map == "section"`），而不是拆出来的片段行。
- 若标题标签无法在源文中定位（少见的非常规标记），引用可能退化为整文件或近似范围（`line_map == "approximate"`）。
- 节范围内若夹着已剥离的导航 HTML，引用仍覆盖那一行范围，正文里不会出现这些导航文字。
- 源文件若混用少见的换行约定，极端情况下行号可能差一行。

`extras.line_map` 为 `source` 表示该块对应定位到的标题区间。

## 冒烟与测试

```bash
PYTHONPATH=src python3 -m unittest tests.test_html_ingest -v
```

期望：所有切块带引用；查询上述已知条款命中文章页（`clock_stretching.html` 或合成 WebHelp 样例）且不是目录页；`toc.html` 不会压过条款；GB18030 页可检索且正文含「乱码检测句」和 `CONTROLLER_EVENTS.NACK`，没有 U+FFFD。

## 校准说明（本地公司导出）

已用一份本地保存的公司 HTML 导出做过导入校准（帮助中心 / WebHelp 风格的离线包）。公司原文和切块索引留在仓库外的私有目录，没有写入本仓库，也没有覆盖 I2C 索引。这份校准里正文已经在 HTML 里，不是只靠 JS 注入。处理过的典型问题：

- 嵌套的站点导航在删除父节点后，旧的遍历会撞上已分解的子标签而中断；现在会跳过已删除节点。
- 页眉、页脚、侧栏目录（包括下划线类名里的目录标记）、作者编辑链接、以及“跳转到正文”一类跳转链接，会从切块里去掉，避免短页眉块挤进检索结果。
- 引用仍是源 HTML 的标题行区间。标题行上如果还放了作者编辑控件，起始行可能是那一行，但控件文字不会进正文。
- 只有图、没有 `alt` 的小节会保留 `[image: 文件名]` 占位，避免整节被当成纯标题丢掉。只有标题、没有正文的主题页会留下一条带引用的短切块，而不是从索引里消失。
- 标题里若有行内 `<span>`（例如带范围的编号），会按源标签对齐；行号按换行计数，避免标签恰好在行首时少算一行。

## 尚未覆盖的限制

- 不做在线爬取或登录文档中心。请在可访问的环境把 HTML 存到本地再导入。纯在线文档站仍可能是 403。
- 几乎只有图片 / SVG / canvas、且 `alt` 为空的章节，切块里往往只剩标题和题注，不会识别图里的文字。
- 依赖登录后由脚本拉取正文、或 frameset 把正文放在别的文件里的页面，仍可能切出空壳。这类页面需要先有完整的本地 HTML。
- 未改 OpenTitan I2C 索引；HTML 样例和公司导出都不要写进 `data/index/i2c_chunks.jsonl`。公司导出的索引应放在仓库外的私有路径。
