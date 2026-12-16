# dictPartition — 静态分片词典格式

将 MDX/MDict 生态词典一次性转换为**纯静态 JSON 分片**，部署到 Cloudflare Pages（或任意静态
托管），浏览器端无需任何后端、无需解码 MDX 即可完成流畅查词。格式契约见
[FORMAT.md](FORMAT.md)，查询指南 schema 见 [schema/query-guide.schema.json](schema/query-guide.schema.json)。

## 仓库布局

```
dictPartition/
  FORMAT.md                     # 格式规范（分片策略/字段/匹配模式/跳转/版本/lang）
  schema/query-guide.schema.json# query-guide.json 的 JSON Schema
  sources/<dict-id>/            # 源词典（mdx+mdd+css+授权文件），不部署、不入库外部仓库
  tools/convert/
    mdx2partition.py            # MDX → dictPartition 转换器（可复现）
    validate_partition.py       # 独立校验器（重读源词典，核对词条数/保真/模式/跳转）
  dist/<dict-id>/               # 可直接部署的词典产物（= 下节目录结构）
  templates/{_headers,index.html,404.html}  # Pages 部署配套（转换器自动复制进产物）
  examples/dictQuery.mjs        # 查询参考实现（Node 零依赖，可跑通三模式+跳转）
  docs/QUERY-GUIDE.md           # 查询指南实现说明与样例
  docs/ONE-CLICK-DEPLOY.md      # 一键部署到自己的 Cloudflare Pages（生成独立站点仓库）
  tools/make_deploy_repo.py     # 部署仓库生成器（viewer 作 index.html，含 Actions 工作流）
  templates/viewer.html         # 单文件查词 viewer（按 query-guide 实现，部署即能用）
  VALIDATION.md                 # 样例词典转换校验报告
  DEPLOYMENT.md                 # Cloudflare Pages 部署指南（限制/步骤/缓存/回滚/验收）
```

## 转换器使用

```bash
# 依赖：Python 3.10+，pip install mdict-utils
python tools/convert/mdx2partition.py \
  --src sources/jitendex-mdx-zh \
  --dict-id jitendex-mdx-zh \
  --lang ja-zh \
  --out dist/jitendex-mdx-zh

python tools/convert/validate_partition.py \
  --src sources/jitendex-mdx-zh --dist dist/jitendex-mdx-zh
```

## 产物目录结构（部署单元）

```
dist/jitendex-mdx-zh/
  manifest.json      # 元数据+lang+统计+分片路由（查询第一请求）
  query-guide.json   # 该词典的查询指南/契约
  NOTICE.md          # 授权、来源、署名（CC BY-SA 4.0 等）
  style.css
  index/keys-*.json  # 前方/完全匹配键分片
  index/rev-*.json   # 后方匹配键分片
  index/readings-*.json
  entries/e-*.json   # 词条正文分片
  assets/…           # 图片等资源（原 mdd 内容）
  meta/…             # rewrite-log、diff-report、validation-report
```

## 部署到 Cloudflare Pages

详见 [DEPLOYMENT.md](DEPLOYMENT.md)（限制对照、直传步骤、`_headers` 缓存策略、
revision 更新与回滚、部署后验收清单、许可提醒）。要点：

1. `wrangler pages deploy dist/jitendex-mdx-zh --project-name=<proj>`（或将 `dist/` 作为站点根，
   多词典即多个子目录 `/jitendex-mdx-zh/`、`/<other>/`…）。
2. 约束已内置：单文件 ≤ 20MiB（Pages 上限 25MiB）、单词典文件数 < 10,000（Pages 免费版站点
   上限 20,000）；JSON 分片经 Pages 自动压缩后传输约 8%。
3. 纯静态 GET，无需 Worker/函数；哈希锚点 `#/e/<id>` 不需要 SPA 重写。
4. 渲染端：词条 `html` 放入 `sandbox` iframe，按 query-guide `render` 节注入 style.css。

## 使用方接入（按 query-guide 实现即得闭环）

`GET <base>/manifest.json` → 按 `query-guide.json` steps 实现：
normalize → route（二分 routing）→ match（exact/prefix/suffix 三模式切换）→
candidates（readings 次级）→ detail（entries 分片下标取词）→ render → jump
（`#/e/<id>` 词条内跳转）。每次查词典型只加载 3 个分片文件。

## 已收录词典

| dict-id | lang | 词条(键) | 状态 |
|---|---|---|---|
| jitendex-mdx-zh | ja-zh | 464,928 词条 / 572,514 检索键 | 已转换并通过 24 项校验，见 VALIDATION.md |

## 许可

- 本仓库工具与文档：MIT（自拟，未定则视为项目内部）。
- 各词典数据许可以 `sources/<id>` 与 `dist/<id>/NOTICE.md` 为准（如 Jitendex-ZH：CC BY-SA 4.0）。
