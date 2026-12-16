# Cloudflare Pages 部署指南（dictPartition 产物）

适用对象：`dist/<dict-id>/`（自包含静态词典，见 FORMAT.md §1）。
最后核对：2026-12-16，v1.0.3——关键行为经 `wrangler pages dev` 本地仿真实测（见 §7），
官方限制来源见文末。

## 1. 限制对照

| 项目 | Cloudflare Pages 限制 | dictPartition 约束 | 样例实测（jitendex-mdx-zh） |
|---|---|---|---|
| 单文件大小 | 25 MiB（更大文件需 R2+自定义域） | ≤ 20 MiB | 最大 8.0 MiB（`entries/e-0006.json`） |
| 站点文件数 | 免费版 20,000/站；付费 100,000（需环境变量 `PAGES_WRANGLER_MAJOR_VERSION=4`） | 单词典 < 10,000 | 397 |
| 传输压缩 | 静态资源自动 gzip/brotli | 依赖之 | gzip 后：manifest 10.6KB、索引片 ~140KB、词条片 ~600KB（原始 8.4MB 片） |

一次「加载→搜索→看词条→片内跳转」流量 ≈ 0.75MB（首查询）后续同片仅 10KB 级。
超限预案只有一条：音频类大资源移 R2 公共桶，`manifest.assets.index` 改指绝对 URL
（属部署期映射，记 rewrite-log）。

## 2. 部署形态（二选一，无其他）

- **单词典**：`dist/<dict-id>/` 即站点根。
- **多词典**：`dist/` 即站点根，每词典一个子目录；查询端 base URL = `<site>/<dict-id>/`。
  词典目录内全部是相对路径，任意 base 均可用。

## 3. 部署与本地验证

```bash
npm i -g wrangler && wrangler login

wrangler pages dev dist/jitendex-mdx-zh        # 本地仿真（解析 _headers、自动压缩），发布前必跑
wrangler pages deploy dist/jitendex-mdx-zh --project-name=touitsu-dicts
```

- **用 wrangler CLI，不要用 Dashboard 拖拽**：本样例 628MB/397 文件，浏览器上传不可行；
  wrangler 按内容哈希增量上传，未变更文件不重传、不占请求。
- 每次 deploy 产生新 deployment URL，`*.pages.dev` 别名指向最新版；回滚 = Dashboard 选历史
  deployment Rollback（内容寻址，秒级）。

## 4. `_headers` 与 404（两处实测坑，模板已修正）

产物根部随转换器带三个部署文件（`templates/` 源，转换器自动复制）：

- **`_headers`**：缓存与 CORS。语法约束（官方规范）：
  - 每个规则块**只允许一个路径**（`/NOTICE.md /style.css` 同行双路径无效，会静默不生效）；
  - 多规则命中同一 URL 时头值**逗号拼接**——对 `Cache-Control` 会产生冲突指令，
    因此规则路径不得重叠，**不要用 `/*` 通配叠加**；上限 100 条规则。
- **`404.html` 必须存在**：Pages（含本地仿真实测）在无 `404.html` 时，未命中路径会
  **回退到 `index.html` 并返回 200**。缺分片会被客户端当成有效 JSON 解析。带 `404.html`
  后未命中返回真实 404（实测确认）。
- `index.html`：站点落地页（说明+NOTICE 链接），否则根路径 404、且与上一条共同构成
  200 回退陷阱。注意 Pages 对 `/index.html` 做 clean-URL 308 → `/`。
- CORS（`Access-Control-Allow-Origin: *`）全开为有意设计：允许任意宿主跨域取片
  （Touitsu 本地站、Rikai 预览等）。

## 5. revision 缓存一致性（客户端义务）

分片文件名不含 revision，但内容随 revision 变化，而词条 id 跨 revision 会重排。规则：

1. 客户端**所有分片请求都追加 `?r=<manifest.dict.revision>`**（Pages 缓存键含查询串，
   实测正常服务）。旧 revision 的 URL 自然失效，`/index|entries|assets/*` 因此可安全
   `immutable` 长缓存。
2. `manifest.json` 本身 `max-age=60, must-revalidate`，revision 发布后 ≤60s 全网感知。
3. 宿主本地缓存（IndexedDB/内存）以 `dictId + revision` 为键，revision 变更即整体作废。
4. 部署即整目录替换（deploy 原子切换），不存在新旧文件混杂窗口。

## 6. 部署后验收清单（每条均对应仿真可复现检查）

- [ ] `GET /` 200（落地页）；`GET /manifest.json` 200 且 `stats.keys` 与 VALIDATION.md 一致
- [ ] 三模式各抽 1 词（如 `食べる` exact / `たべ` prefix / `語` suffix）按 query-guide 重放命中
- [ ] 词条内 `#/e/<id>` 跳转不产生 404 分片请求（哈希锚点，本地路由）
- [ ] `GET /entries/e-9999.json` → **404**（验证 404.html 生效，客户端能区分缺片）
- [ ] 含图词条 avif/svg 200；NOTICE.md 可访问（浏览器会作为文件下载，属预期，见 §7）
- [ ] 响应头：JSON 分片 `Cache-Control: … immutable` + `Access-Control-Allow-Origin: *`

许可：公开站只部署可再分发词典（样例 CC BY-SA 4.0，NOTICE 不可移除，衍生部署保持同许可）。

## 7. 本地仿真记录（2026-12-16，`wrangler pages dev`，workerd 运行时）

实测通过：manifest/分片 gzip 自动压缩与 Content-Type；`_headers` 规则生效（含修正前
双路径规则不生效的反证）；无 `404.html` 时缺路径 200+HTML 回退 → 加文件后 404；
`?r=` 查询参数不影响取片；根路径经 index.html 200、`/index.html` 308 clean-URL。

**仿真未覆盖（边缘行为，发布后按 §6 复查）**：真实边缘缓存命中率、brotli（仿真仅 gzip）、
免费版 20,000 文件与 `PAGES_WRANGLER_MAJOR_VERSION=4` 行为、`text/markdown` 在各浏览器的
下载/渲染差异（NOTICE.md 显示行为以线上为准）。

Sources:
- [Limits · Cloudflare Pages docs](https://developers.cloudflare.com/pages/platform/limits/)
- [Headers (_headers) · Cloudflare Pages docs](https://developers.cloudflare.com/pages/configuration/headers/)
