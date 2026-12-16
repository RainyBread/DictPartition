# 查询指南（QUERY-GUIDE）实现说明与样例

本文面向**词典使用方**（Web/App 前端、云端 worker、AI Agent），讲解如何按每部词典目录内的
`query-guide.json` 实例（结构契约见 [schema/query-guide.schema.json](../schema/query-guide.schema.json)）
实现完整查词闭环。可运行参考实现：[examples/dictQuery.mjs](../examples/dictQuery.mjs)（Node ≥18 零依赖，
浏览器端仅需替换 `loadJson` 为 `fetch`）。

## 0. 加载模型（为什么不会全量下载）

| 时机 | 加载文件 | 实测传输大小（gzip，`wrangler pages dev` 仿真） |
|---|---|---|
| 会话启动 | `manifest.json`（含全部路由表） | 10.6KB（原始 48KB） |
| 每次查询 | 1 个命中索引分片（keys/rev/readings 之一） | ~140KB |
| 查看详情 | 1 个词条分片 `entries/e-XXXX.json` | ~600KB（原始 8.4MB） |
| 词条跳转 | 通常同片免载；跨片 +1 请求 | 同词条分片 |

一次「搜索→看词条→跳转两次」典型流量 < 2MB。分片按 UTF-16 键序聚类，相邻词的词条同片，
连续浏览几乎不再拉新片。

## 1. 七步契约（query-guide `steps` 总览）

| step | 做什么 | 关键约束 |
|---|---|---|
| `normalize` | 输入归一化 | 必须与构建期同一管线（manifest.normalization 顺序） |
| `route` | 二分 `routing.<kind>.first` 定位分片 | 比较序见 §2 |
| `match` | 片内二分+扫描 | exact 等值 / prefix startsWith / suffix 反序后 prefix |
| `candidates` | 合并去重排序 | 顺序 `exact → readings → prefix`，按 entryRef 去重，默认 limit 20 |
| `detail` | entryRef → 词条对象 | `"shardIndex:pos"`，见 §4 |
| `render` | 注入样式+沙箱渲染 | style.css 全局一次；html 不解析不转文本 |
| `jump` | `#/e/<id>` 直载；`#/q/<词>` 重入 | 见 §5 |

## 2. 排序与比较（最重要的互操作细节）

分片内 `items` 按 **UTF-16 code-unit 字典序**排列——等价于 JS 原生 `a < b`、C#/Java 字符串
比较、`Array.prototype.sort()` 默认序。实现方**直接使用语言的默认字符串比较即可**。

> ⚠️ Python 注意：`s.encode('utf-16-le')` 的字节序**不是** code-unit 序（低字节在前会把
> 汉字/假名段整体错排）。Python 侧必须用 `s.encode('utf-16-be')` 作排序键。
> （dictPartition 转换器 v1.0.1 起已修正，详见 VALIDATION.md。）

二分定位伪码（JS）：

```js
// routing: [{file, first, last, count}...]，已按 first 升序
let lo = 0, hi = routing.length;
while (lo < hi) { const m = (lo + hi) >> 1; if (routing[m].first <= key) lo = m + 1; else hi = m; }
const shard = routing[Math.max(lo - 1, 0)];
```

**跨片续扫**：片内扫描到末尾且前缀仍匹配时，顺序请求 `routing` 的下一分片继续，直至非命中
即停（FORMAT.md §3；参考实现 `#scan` 的 `si++` 循环）。

## 3. 三种匹配模式

| 模式 | 索引 | 输入处理 | 算法 |
|---|---|---|---|
| 完全 | `routing.keys` | normalize | 二分定位后收集所有 `item[0] === nk`（同键可多词条） |
| 前方 | `routing.keys` | normalize | 二分定位后向右 `startsWith` 连续扫描 |
| 后方 | `routing.rev` | normalize → **反转字符序** | 对 `nk[::-1]` 做前方扫描；结果即原词表 |

读音候选（`features.readings=true` 时）：输入为假名而词典未收假名键的场景，用
`routing.readings` 走前方扫描补充命中；参考实现将其合并在 candidates 步。

## 4. 词条定位与 id 反查

- `entryRef = "shardIndex:pos"` → `routing.entryShards[shardIndex].file` → `.entries[pos]`。
- 词条 `id`（`e000000` 起 0 基）＝全局词条序号：对各片 `count` 前缀和二分即可从 id 反推
  `entryRef`（无需额外映射文件）。参考实现 `entryById()`。

## 5. 跳转与渲染契约

- 词条内链接已在构建期改写：`href="#/e/e221823"`（解析成功，直载词条）或
  `href="#/q/<查询词>"`（兜底，回 §1 查询流程）。宿主监听点击（iframe 内用 postMessage 桥接）
  按前缀分派即可，**无需运行时再解析 entry://**。
- 渲染：`<iframe sandbox="allow-scripts">`（禁 same-origin）+ 全局注入一次 `style.css`；
  词条 HTML 原样 `srcdoc`/写入 body，外部 http 链接保持原样由浏览器处理。
- 同键多记录（原词典 `hr` 分隔语义）：exact 返回的多个 entryRef 依序渲染拼接。

## 6. 示例（以 jitendex-mdx-zh 实测，命令均在仓库根执行）

<!-- EXAMPLES-START -->

```console
$ node examples/dictQuery.mjs dist/jitendex-mdx-zh exact 食べる
exact 食べる: 1 hit(s)
 e133907 [たべる, 食べる] 食べるたべる★一段他动词吃もっと果くだ物ものを食たべるべきです。…

$ node examples/dictQuery.mjs dist/jitendex-mdx-zh exact α分類学     # 同键多记录：依序拼接
exact α分類学: 2 hit(s)
 e001592 [α分類学] α分類学アルファぶんるいがく名词α分类学词形…
 e001593 [α分類学] α分類学旧字体⟶αアルファ分ぶん類るい学がくα分類学: 重定向自 α分類学…

$ node examples/dictQuery.mjs dist/jitendex-mdx-zh prefix たべ --limit 3
prefix たべ: 3 hit(s)
 e133868 [たべあきる, 食べ飽きる] …  e133869 [たべあるき] …  e133870 [たべあるく, 食べ歩く] …

$ node examples/dictQuery.mjs dist/jitendex-mdx-zh suffix 語 --limit 3   # 全库 1250 命中，跨 29 片续扫
suffix 語: 3 hit(s)
 e427726 [語] …  e000397 [１語] …  e415496 [英々語] …

$ node examples/dictQuery.mjs dist/jitendex-mdx-zh jump e133907         # 词条内 #/e/<id> 直载
jump e133907: 1 hit(s)
 e133907 [たべる, 食べる] 食べるたべる★一段他动词吃…
```

要点：`suffix` 与 `exact α分類学` 验证了 §2 的比较序修正（修复前这两类查询在 JS 端 0 命中）；
`exact 食べ` 返回 0 属正确行为（该形不是词头，应切 prefix 模式）。
<!-- EXAMPLES-END -->

## 7. 错误处理与缓存

- 分片 404/解析失败：**明确报错，不静默降级**（对齐 Touitsu `missing_index` 原则）。
  部署侧必须带 `404.html`，否则 Pages 会把未命中路径回退成 `index.html` 且状态 200
  （实测，见 DEPLOYMENT.md §4），客户端务必校验 `content-type: application/json`。
- **revision 缓存串扰**：所有远端分片请求追加 `?r=<manifest.dict.revision>`
  （DEPLOYMENT.md §5；本地文件读取无需）。
- 宿主缓存键：`dictId + manifest.dict.revision`；revision 变更即全量失效（id 不跨 revision 稳定）。
- 客户端 LRU 建议：manifest 常驻；索引/词条分片缓存 20–50 片（IndexedDB 或内存均可）。

## 8. 与 Touitsu 本地检索线的语义差异

静态格式 v1 **不含**：活用还原（deinflect，纯函数可另行移植到客户端）、全文 FTS、词频排序、
跨词典聚合。查询语义（归一化、范围匹配、候选次序、跳转、多记录拼接）与
`src/touitsu/core/lookup.py`、`api/suggest` 行为对齐，两端结果应一致——排序键修正后由
`examples/dictQuery.mjs` 与 `validate_partition.py` 双端互验。
