# {TITLE} — dictPartition 静态词典站点

可直接部署到你自己 Cloudflare Pages 的独立词典仓库（打开即查词）。

- 词典：`{DICT_ID}`（语言代码 `{LANG}`）
- 词条 {ENTRIES} / 检索键 {KEYS}
- 授权：`site/NOTICE.md`（{LICENSE}，**部署分发须保留署名**）

## 方式一（推荐）：GitHub 仓库 + Cloudflare Pages Git 集成

1. 把本目录 push 到你自己的 GitHub 仓库（内容已含一次初始提交；pack 体积实测 ~80MB 量级）。
2. Cloudflare Dashboard → Workers & Pages → Create → Pages → **Connect to Git** 选该仓库。
3. 构建设置：Framework preset 选 **None**，Build command **留空**，
   Build output directory 填 **`site`**。
4. Save and Deploy。之后每次 `git push` 自动更新；回滚在 Pages 的 Deployments 里点历史版本。

## 方式二：GitHub Actions + wrangler（不想连 Git 集成时）

1. 在 Cloudflare 创建 API Token（模板 `Pages: Edit`）并记下 Account ID。
2. 本仓库 Settings → Secrets and variables → Actions 添加
   `CLOUDFLARE_API_TOKEN`、`CLOUDFLARE_ACCOUNT_ID`、变量 `CF_PAGES_PROJECT`（项目名，不存在会自动创建）。
3. push 到 main 或手动 Run workflow，即部署 `site/`。

## 部署后自检

打开站点根路径即为查词页面。建议部署后验收：
完全 `食べる`、前方 `たべ`、后方 `語` 各有命中；点击词条内跳转不产生 404；
`GET /entries/e-9999.json` 应返回 404（非 200 回退页）。

## 格式与再生成

本站点由 dictPartition 项目的 `tools/make_deploy_repo.py` 从 `dist/{DICT_ID}/` 生成；
词典更新 = 重新转换 + 重新生成 + push，revision 变化后
客户端缓存经 `?r=<revision>` 自动失效。查询契约文件：`site/query-guide.json`。
