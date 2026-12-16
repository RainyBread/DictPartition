# 一键部署到自己的 Cloudflare Pages

目标：拿到一部已转换好的 dictPartition 词典后，**不开编辑器、不装构建工具**也能上线，
打开站点即可查词。由 `tools/make_deploy_repo.py` 生成独立部署仓库实现。

## 生成部署仓库（词典作者侧，一次性）

```bash
# 在 dictPartition 仓库根
python tools/convert/mdx2partition.py --src sources/jitendex-mdx-zh \
  --dict-id jitendex-mdx-zh --lang ja-zh --out dist/jitendex-mdx-zh
python tools/convert/validate_partition.py --src sources/jitendex-mdx-zh --dist dist/jitendex-mdx-zh
python tools/make_deploy_repo.py --dist dist/jitendex-mdx-zh --out deploy/jitendex-mdx-zh-site
```

产物结构（自带初始 git 提交，未 push、未建远端）：

```
deploy/jitendex-mdx-zh-site/
  site/                    # Pages 输出目录 = 词典产物 + viewer(index.html)
  .github/workflows/deploy.yml
  README.md                # 给最终用户的两种方式说明
```

## 最终用户侧：两条路，都够"一键"

**方式一 · Pages Git 集成（零 token，推荐）**
把 `deploy/<id>-site/` push 到用户自己的 GitHub 仓库 → Cloudflare Dashboard 连仓库 →
Build output directory 填 `site` → Save and Deploy。此后 push 即更新，回滚点历史 deployment。

**方式二 · 本仓库自带 GitHub Actions**
在仓库 secrets 填 `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID`，variables 填
`CF_PAGES_PROJECT`，push 或手动 Run workflow 即部署（无需在 Dashboard 建项目，
wrangler 自动创建）。

## 为什么这些路线可行（实测依据，2026-12-16）

- dist 全量 397 文件 / 628MB 原始，**git pack 实测 ≈ 80MB**（JSON 重复度高），
  低于 GitHub 体验阈值与 Pages Git 集成常规限制；单文件最大 8.0MiB < 25MiB。
- `wrangler pages dev` 仿真确认：`_headers` 生效、gzip 自动、404.html 防 200 回退、
  `?r=<revision>` 缓存串扰防护（详见 DEPLOYMENT.md §4/§5/§7）。
- viewer（`site/index.html`）严格按 `query-guide.json` 实现，同时作为「指南足以让使用方
  实现查词闭环」这一验收标准的可运行证明。

## 已知边界

- 多词典合一站点：v1 生成器以单词典为站点根；多词典需自建 `site/<id>/` 布局并用
  viewer 的 `?d=<dict-id>` 参数，文档未展开（需求确认后再做）。
- 词典数据许可：模板仓库不含词典；部署者须遵守 `site/NOTICE.md` 的署名/相同方式共享义务。
- 大音频词典：先按 DEPLOYMENT.md §1 的 R2 方案处理再运行生成器。
