# 署名与许可说明 / Attribution and License Notice

本 MDX 词典是对 **Jitendex.org [2026-08-11] 中文版 全库校订去重版**
（Yomitan 格式词典包）的格式转换产物。除格式转换与下列技术性调整外，释义、例句、
词性、注音、图片及来源标注等数据内容均来自原词典包，未作改动。

## 上游成果与署名（Upstream works and attribution）

- **中文版 Jitendex（jitendex-yomitan-zh）**
  - 仓库：https://github.com/greyindex/jitendex-yomitan-zh/
  - 版本：Jitendex.org [2026-08-11] 中文版 全库校订去重版（revision:
    2026.08.11.0.zh-common5-luna-20260921.zh-common20-gpt6luna-20260923.zh-fullreview-20260927.dedup-20260927）
  - 上游仍为 Jitendex 2026-08-11；来源为 Jitendex / JMdict / Tatoeba，沿用原署名与许可。
  - 历史词频来自 Jiten Global 26-09-19 / CC BY-SA 4.0。
  - 许可：Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)
    https://creativecommons.org/licenses/by-sa/4.0/

- **Jitendex（原版）**
  - Original Jitendex by Stephen Kraus. Support the original project: https://ko-fi.com/jitendex
  - © CC BY-SA 4.0 Stephen Kraus 2023-2026
  - You are free to use, modify, and redistribute Jitendex files under the terms of the
    Creative Commons Attribution-ShareAlike License (V4.0).
  - Jitendex includes material from several copyrighted sources in compliance with the
    terms and conditions of those projects.

- **JMdict（EDICT, etc.）**
  - Dictionary data provided by the Electronic Dictionaries Research Group (EDRDG).
  - https://www.edrdg.org/ （EDRDG License）

- **Tatoeba（例句）**
  - Example sentences (Japanese and English, and their Chinese translations in this package)
    are provided by Tatoeba (https://tatoeba.org/). This data is licensed CC BY 2.0 FR
    (https://creativecommons.org/licenses/by/2.0/fr/).

- **Kanji alive（发音音频）**
  - Example pronunciation audio is provided by the Kanji alive project under a
    Creative Commons Attribution 4.0 International License (CC BY 4.0).

- **JmdictFurigana（注音位置信息）**
  - Positional information for the furigana displayed in headwords is provided by the
    JmdictFurigana project. This data is distributed under a Creative Commons
    Attribution-ShareAlike License.

- **HanaMinA / 花園フォント（罕见字字形 SVG 图片）**
  - `jitendex/HanaMinA/*.svg` 来自 Hanazono Font / HanaMinA（GlyphWiki Project）。
  - 双重许可：Hanazono Font License 与 SIL Open Font License 1.1。
  - 完整许可文本见随附的 `HanaMinA-LICENSE.txt`。

- **插图与外部图像**
  - 词条内插图（`jitendex/graphics/*.avif`）的原始作者与许可信息保留在各词条的
    图片署名（graphic-attribution）链接中（主要为 Wikimedia Commons 的 CC 许可作品）。

## 本 MDX 转换所作的改动（Changes in this conversion）

- 将 Yomitan 词条库（`term_bank_*.json`）与 `styles.css`、图片资源转换为 MDict
  `.mdx` + `.mdd` 格式；结构化释义转换为 HTML。
- 为 `term ≠ reading` 的词条追加读音（假名）检索键，内容与对应词条相同。
- 同一检索键的多条记录用一条分隔线合并为一条记录。
- 词条内 Yomitan 交叉引用链接 `?query=…` 改写为跨阅读器兼容的 `entry://…` 链接；
  外部链接保持原样。
- 图片资源与样式表打入 `.mdd`（`\style.css`、`\jitendex\…`），同时在 MDX 同目录
  提供 `style.css` 与 `<词典名>.css` 以兼容 EBWin4。
- 样式表按原 Jitendex `styles.css`（CC BY-SA 4.0）改编为不依赖 CSS 嵌套/变量的
  跨阅读器版本；未使用 Yomitan 扩展的 GPL-3.0 样式表。
- 在 MDX 头部 Description 与词典内“版权与署名”词条中补充完整署名与许可信息。

本转换产物沿用原词典许可：**CC BY-SA 4.0**。

## 转换工具（Tooling）

- 转换脚本：本项目 `tools/yomitan2mdx.py`（Python），使用 `mdict-utils` 写入
  MDX/MDD；跨阅读器 `entry://` 链接规则参考 `_fixtools/mdxfix/links.py`。
- `pangloss`（GPL-3.0，https://github.com/daxida/pangloss）仅用于前期可行性验证，
  未包含在本产物中；本产物不包含 pangloss 生成的任何代码或样式。


- 转换构建时间：2026-12-16
- 源词典包：jitendex-yomitan-zh-full-review-dedup-20260927
