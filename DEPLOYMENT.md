# Cloudflare Pages 部署指南（dictPartition 产物）

适用对象：`dist/<dict-id>/` 目录（自包含静态词典，见 FORMAT.md §1）。
最后核对：2026-12-16，Cloudflare 官方限制见文末来源。

## 1. 限制对照（为什么直接可用）

| 项目 | Cloudflare Pages 限制 | dictPartition 自设约束 | 样例实测 |
|---|---|---|---|
| 单文件大小 | **25 MiB**（超限需改用 R2 + 自定义域） | ≤ 20 MiB | 最大 8.01 MiB |
| 站点文件数 | 免费版 **20,000**/站；付费版 100,000（需设环境变量 `PAGES_WRANGLER_MAJOR_VERSION=4`） | 单词典 < 10,000 | 394 |
| 传输压缩 | 静态资源自动 gzip/brotli | 依赖之 | JSON 分片 gzip 后约 **7.7%**（实测抽样），一次查词典型下载 ≈ 0.1–0.8MB |
| 请求模式 | 纯静态 GET | manifest → 1 键片 → 1 词条片，≤3 请求 | ✓ |

> 若单词典逼近 10,000 文件（超大型词典 + 大量音频）：优先增大 entries 分片目标体积；
> 仍超限则把 `assets/` 音频放 R2 公共桶并以 `manifest.assets.index` 指向绝对 URL
> （属于格式允许的部署期映射，记入 rewrite-log）。

## 2. 部署形态选择

- **A. 单词典 = 站点根**（推荐起步）：上传 `dist/jitendex-mdx-zh/`，站点即该词典。
- **B. 多词典 = 子目录**：上传 `dist/`，每部词典一个目录 `/jitendex-mdx-zh/`…；
  查询端以 base URL `<site>/<dict-id>/` 加载 `manifest.json`，词典目录内部全是相对路径，
  任意 base 下均可用（FORMAT.md §6）。
- 多词典站点注意各目录互相独立，可增量重传（Pages 按内容哈希去重，未变更文件不占额度）。

## 3. 部署步骤

```bash
npm i -g wrangler && wrangler login

# 首次创建 + 上传（目录形态 A）
wrangler pages deploy dist/jitendex-mdx-zh --project-name=touitsu-dicts

# 本地预览（等价 Pages 行为，含自动压缩）
wrangler pages dev dist/jitendex-mdx-zh
```

Dashboard 亦可 Operations → Pages → Direct Upload 拖入 `dist/<dict-id>/`。
每次 deploy 生成新 deployment URL；`*.pages.dev` 为正式别名，旧 deployment 保留可回滚。

## 4. 缓存与响应头（`_headers` 文件，放站点根）

词条 id 仅同 revision 内稳定（FORMAT.md §10），**revision 更新必须整站替换并让
manifest 及时失效**，因此：

```
/manifest.json
  Cache-Control: public, max-age=60, must-revalidate
  Access-Control-Allow-Origin: *

/query-guide.json
  Cache-Control: public, max-age=600
  Access-Control-Allow-Origin: *

/index/*
  Cache-Control: public, max-age=604800, immutable
  Access-Control-Allow-Origin: *

/entries/*
  Cache-Control: public, max-age=604800, immutable
  Access-Control-Allow-Origin: *

/assets/*
  Cache-Control: public, max-age=31536000, immutable
  Access-Control-Allow-Origin: *

/NOTICE.md /style.css
  Cache-Control: public, max-age=3600
  Access-Control-Allow-Origin: *
```

- 不需要 `_redirects`：词条跳转用哈希锚点 `#/e/<id>`（浏览器不发起请求，由宿主路由处理）。
- CORS 全开是有意为之：设计目标是任何宿主（Touitsu 本地站、Rikai 网页预览等）可跨域取片渲染。
- 渲染端安全：词条 HTML 必须放入 `<iframe sandbox="allow-scripts">` 或等效净化容器
  （query-guide `render` 节），Pages 侧无 HTML，不存在 XSS 直达面。

## 5. 更新与回滚

1. 重跑转换器 → `dist/<dict-id>/`（幂等，同 revision 字节级一致）。
2. 跑校验器通过后 `wrangler pages deploy`。
3. 新 revision 词条 id 不保证兼容旧值：宿主以 `manifest.dict.revision` 为缓存键
   （旧 revision 的本地缓存整体作废）；需要新旧并存的灰度期，可临时用形态 B 加
   `/<dict-id>-rev2026.08.11/>` 目录。
4. 回滚：Dashboard 选择历史 deployment → Rollback（内容寻址，秒级）。

## 6. 部署后验收清单

- [ ] `GET /manifest.json` 200，`format == "dictPartition/1.0"`，`stats.keys` 与 VALIDATION.md 一致
- [ ] 完全匹配：按 query-guide 步骤查 `食べる` → 命中词条并渲染，样式与源 MDX 一致
- [ ] 前方/后方：查 `たべ`(prefix)、查 `語`(suffix) → 候选列表含预期词
- [ ] 词条内跳转：点击正文 `#/e/…` 链接 → 加载目标词条，无 404 分片
- [ ] 资源：含图词条 avif/svg 正常显示（assets 路径 200）
- [ ] `NOTICE.md` 可公开访问（CC BY-SA 4.0 署名义务，部署即分发，**不得移除**）

## 7. 许可提醒

公开站点仅部署已确认可再分发的词典（本样例 jitendex-mdx-zh：CC BY-SA 4.0，衍生部署须
保持同许可并保留署名链，见 NOTICE.md）。商业词典仅可部署到受访问控制的私有环境。

Sources:
- [Limits · Cloudflare Pages docs](https://developers.cloudflare.com/pages/platform/limits/)
