# dictPartition 静态分片词典格式 v1.0

状态：v1.0 草案（2026-12-16）。目标：将 MDX/MDict（及 GoldenDict、EBWin4 生态可解析的词典）
一次性转换为**纯静态 JSON 分片**，直接部署 Cloudflare Pages，浏览器端按
`query-guide.json` 即可实现「输入 → 归一化 → 分片路由 → 候选词 → 匹配 → 详情 → 词条跳转」闭环，
全程无需解码 MDX。

设计沿袭 Touitsu 本地检索系统的已验证经验：正文永不入库/不解析（保真）、键索引四列
（key / key_norm / key_rev / readings）、范围谓词代替 LIKE、`entry://` 与资源路径构建期改写。

## 0. 术语

- **词条 entry**：一段完整正文（HTML）及其全部检索键。同一正文的 term 键、读音键合并为一条
  多键词条（与 MDX 显示行为一致）。
- **检索键 key**：用户在搜索框可能输入的词头字符串。区分 `raw`（原样）与 `norm`（归一化）。
- **分片 shard**：一个 JSON 文件，任意单文件 ≤ **20 MiB**（Cloudflare Pages 上限 25MiB，留余量），
  单部词典总文件数 **< 10,000**。
- **entryRef**：词条定位符，`"<entryShard序号>:<分片内下标>"`，如 `"7:231"`。

## 1. 目录结构（一部词典 = 一个自包含目录）

```
<dict-id>/                     # 例 jitendex-mdx-zh
  manifest.json                # 元数据 + 统计 + 全部路由表（查询第一个加载的文件）
  query-guide.json             # 该词典实例化的查询指南（契约，见 §6）
  NOTICE.md                    # 授权/署名/来源（从源词典保留，可能含 ATTRIBUTION 原文）
  style.css                    # 词典样式表（多份时主样式；其余在 assets/）
  index/
    keys-XXXX.json             # 归一化键升序分片 → 精确 + 前方匹配
    rev-XXXX.json              # 归一化键反转后升序分片 → 后方匹配
    readings-XXXX.json         # 假名读音 → entryRef 分片（见 §5）
  entries/
    e-XXXX.json                # 词条正文分片（按键序聚类，相邻键词条同片）
  assets/
    <相对子路径>            # 源 .mdd 资源按原相对目录结构落位（如 assets/jitendex/graphics/x.avif）
  meta/
    rewrite-log.json           # 全部非保真改写计数与规则版本
    link-map.json              # （可选）entry:// 原查询词 → entryId 解析样本/兜底表
    diff-report.md             # 人类可读差异说明
  _headers / index.html / 404.html  # 部署配套（转换器自 templates/ 复制；404.html 必含，
                                    # 否则 Pages 缺片请求会 200 回退 index.html，见 DEPLOYMENT.md §4）
```

根目录可再放站点级 `site-manifest.json` 汇总多部词典（各子目录仍独立可部署）。

## 2. manifest.json

```jsonc
{
  "format": "dictPartition/1.0",
  "generated": "2026-12-16T12:00:00Z",
  "converter": {"tool": "mdx2partition", "version": "1.0.0", "rules": {...}},
  "dict": {
    "id": "jitendex-mdx-zh",
    "title": "Jitendex.org [2026-08-11] 中文版 全库校订去重版",
    "lang": "ja-zh",                  // 查询语言-释义语言，见 §7
    "queryLangs": ["ja"], "targetLangs": ["zh", "en"],
    "revision": "2026.08.11.0.zh-...-dedup-20260927",
    "license": "CC BY-SA 4.0",
    "notices": ["NOTICE.md"],
    "source": {"format": "mdx", "engineVersion": "2.0", "file": "sources/...", "mtime": "..."}
  },
  "normalization": ["nfkc", "kana-fold", "casefold", "strip", "collapse-space"],
  "sortOrder": "utf-16-code-unit",    // 分片内键序基准，JS 默认 < 比较即一致
  "stats": {"entries": 0, "keys": 0, "keysNorm": 0, "readings": 0, "assets": 0,
            "htmlBytesRaw": 0, "htmlBytesOut": 0},
  "limits": {"maxFileBytes": 20971520, "targetEntryShardBytes": 8388608,
             "targetKeyShardKeys": 20000, "maxKeyShardBytes": 20971520},
  "routing": {
    "keys":     [{"file": "index/keys-0000.json", "first": "…", "last": "…", "count": 20000, "bytes": 123}],
    "rev":      [{"file": "index/rev-0000.json", "first": "…", "last": "…", "count": …}],
    "readings": [{"file": "index/readings-0000.json", "first": "…", "last": "…"}],
    "entryShards": [{"file": "entries/e-0000.json", "count": …}]
  },
  "assets": {"index": {"\\style.css": "style.css", "jitendex/graphics/x.avif": "assets/jitendex/graphics/x.avif"},
             "pathRules": ["backslash-to-slash", "percent-decode", "mdd-root-css-to-site-root"]},
  "features": {"modes": ["exact", "prefix", "suffix"], "readings": true,
               "deinflect": false, "fulltext": false, "audio": false}
}
```

查询时只加载：`manifest.json` → 命中路由的 1 个 `keys-*`（或 `rev-*`/`readings-*`）→
命中的 1 个 `entries/e-*`。典型一次查词 ≤3 个请求。

## 3. 键索引分片

```jsonc
// index/keys-0000.json — items 按 norm 键「utf-16 code-unit 升序」
{"shard": "keys-0000", "kind": "keys",
 "items": [["たべる", "12:3"], ["たべもの", "12:9"], ...]}
```

- 一个 norm 键可出现多次（指向不同词条，对应原词典同键多记录；前端按序 `<hr>` 拼接展示）。
- 键不做任何形态改写：raw 键的 norm 形式即匹配形式；原 raw 键可从词条 `keys` 数组取得用于展示。
- `rev-XXXX.json` 同构，键为 norm 反转串；后缀匹配时把输入反转后走完全相同流程。
- 分片边界携带 last/first，跨片前缀溢出由 `routing.keys` 顺序续扫：分片按全局排序连续打包，
  客户端命中到达片尾且下一片首键仍以输入为前缀时，顺序请求下一片继续扫描，直到非命中即停
  （无片数上界字段，该顺序续扫即规范行为）。

## 4. 词条分片

```jsonc
// entries/e-0000.json
{"shard": "e-0000", "kind": "entries",
 "entries": [
   {"id": "e000012", "keys": ["食べる", "たべる"], "nk": ["たべる"],
    "html": "<div class=\"entry\">…</div>"}
 ]}
```

- `id`：`"e" + 6位十进制`（**0 基**，自 `e000000` 起），按主键排序序生成；
  **同一 revision 内稳定**（跨 revision 不保证）。
- `keys`：该词条全部 raw 检索键（含 term 键与读音键），首元素为主键。
- `nk`：主键的 norm 形式（供前端高亮/回显）。
- `html`：**原样正文**，仅允许 §8 所列三类改写。

## 5. 读音索引（readings）

用途：词典本身未把假名读法收为检索键时（多数日日/日英 MDX 如此），保证假名输入能命中汉字词头。

- **规范最小充分来源**：从词条多键集合派生——同一 entry 内「纯假名 norm 键」与非假名键共存时，
  输出 `kana_norm → entryRef`；确定性、无歧义，v1 转换器以此为准。
- 可选增强（转换器配置开启）：从主键 `<ruby>漢字<rt>かな</rt></ruby>` 提取读音补充。
- 若源词典已有假名键（如 jitendex-mdx-zh），readings 分片仍生成（内容可能冗余），保证查询指南统一。
- 查询流程中 readings 是**次级候选**：exact/前缀命中不足时再查（见 query-guide `steps`）。

## 6. query-guide.json（查询指南契约）

每个词典目录内实例化一份，结构见 `schema/query-guide.schema.json`。核心是**有序 steps**，
使用方按 steps 实现即可获得流畅查询：

1. `normalize`：按 manifest.normalization 顺序对用户输入做归一化（纯函数，逐条给出算法）。
2. `route`：在 routing.keys 中二分 `first` 定位分片。
3. `match`：按模式在分片内二分（exact / prefix 顺序右扫 / suffix 走 rev 流程）。
4. `candidates`：合并 readings 命中（若 features.readings），去重排序，上限建议 20。
5. `detail`：取 entryRef → 定位 `routing.entryShards` 文件 → 数组下标取词条。
6. `render`：注入 style.css（全局一次），html 直接渲染进沙箱容器。
7. `jump`：`href="#/e/<id>"` 点击 → 直接加载该 id 词条；`#/q/<query>` → 回到步骤 1。

指南中所有文件路径均相对词典目录根；部署在任意 base URL 下均可用。

## 7. 语言代码（lang）

`lang = "<查询语言>-<释义语言>"`（小写 BCP-47 简化子标签，多值时 queryLangs/targetLangs 数组）。
示例：`ja-zh` 日语查询中文释义；`en-us` 英语学习词典（英语查英语，美式）；`ja-ja` 日日；
`zh-ja` 中日。转换器从源词典 Title/Description 或转换参数推断，写入 manifest 并可人工修正。

## 8. 保真原则与允许的改写（全部记入 rewrite-log.json）

目标：样式、内容、词条数与原词典**无差异**。仅允许以下必要改写：

| # | 改写 | 原因 | 可逆性/记录 |
|---|------|------|------------|
| R1 | 剥离词条**前导** `<link rel=stylesheet href=…>`，由宿主全局注入 style.css；文档中间的样式链接保留（其 href 若指向根 style.css 则相对可解析） | 每片重复注入无意义且膨胀 | 记录剥离次数与原 href |
| R2 | `href="entry://X"` → `href="#/e/<id>"`；解析失败 → `#/q/<X>` | 静态锚点跳转 | 计数 + link-map 兜底 |
| R3 | 资源引用（img/audio/css url()）指向 mdd 内路径 → `assets/` 静态路径 | 静态托管 | index 映射全量保留于 manifest |
| R4 | 外链不动；`sound://`、`@@@LINK=`、`<a name>` 等 v1 未支持构造 → 原样保留并记录 | 不猜测、不丢内容 | rewrite-log 计数 |

词条数校验基准：**检索键总数**与**唯一正文数**双口径都要对齐源 MDX。

## 9. 匹配模式语义（与原系统对齐）

- **完全（exact）**：norm 输入在 keys 分片二分，返回该键全部 entryRef。
- **前方（prefix）**：二分定位起点，向后连续扫描直至键不再以输入开头（可跨片）。
- **后方（suffix）**：`rev(norm(输入))` 在 rev 分片做前缀扫描。
- 三模式互斥切换由 UI 决定；全文检索（FTS）v1 不提供，`features.fulltext=false`。

## 10. 版本与兼容

- `format` 字段（`dictPartition/1.0`）为协议版本；同 major 只允许追加字段。
- 分片 JSON 顶层保留 `kind`，客户端遇未知 kind/字段必须忽略并继续（forward compatible）。
- 转换器幂等：同一源 + 同一 converter 版本必须产出字节级一致（时间戳字段除外）。

### 变更记录

- 2026-12-16 v1.0.3：部署仿真修订——目录新增部署配套 `_headers`/`index.html`/`404.html`
  （转换器自 templates/ 产出）；确立 `?r=<revision>` 缓存失效约定（DEPLOYMENT.md §5）；
  修正 `_headers` 语法误用（单路径/规则不可重叠）。协议分片字段无变化。
- 2026-12-16 v1.0.2：转换器等效性修正——分片排序键修正为与 §3「utf-16 code-unit 升序」一致
  （Python 实现必须用 `encode('utf-16-be')`，`utf-16-le` 为已知陷阱，两端互验见
  VALIDATION.md §7 / docs/QUERY-GUIDE.md §2）。
- 2026-12-16 v1.0.1：按 jitendex-mdx-zh 首次转换落地补充勘误——assets 保留原相对目录结构且
  `\style.css` 落站点根；entry id 0 基明确；跨片续扫为规范行为；readings 以多键派生为最小充分
  来源（ruby 提取为可选增强）；R1 明确仅剥离前导样式链接。
