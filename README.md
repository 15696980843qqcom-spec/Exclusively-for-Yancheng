# 韩版衣服风格导航 · 每日自动更新模板

已从原本约 10 MB 的单文件 HTML 拆分为轻量的 **页面 + 数据 + 定时抓取脚本** 结构：

- `index.html`：前端页面（约 50 KB），打开时自动读取 `data.json?t=...` 并动态显示最新日期
- `data.json`：6 个平台的卡片与轮播数据（支持单站独立更新时间与容错状态）
- `assets/`：从原 HTML 提取出来的 12 张默认轮播图（本地兜底，确保首次打开立即可用）
- `scripts/update_kfashion.py`：每日抓取脚本（已内置 `LEWKIN` 公开 JSON 接口和 `MUSINSA USA` Playwright 无头浏览器示例，其余 4 站预留扩展钩子）
- `.github/workflows/update_data.yml`：GitHub Actions 定时任务（每天北京时间 09:00 自动跑一次，也支持手动点运行）

## 快速部署步骤

1. **新建 GitHub 仓库并上传本目录所有文件**
   - 保持 `.github/workflows/update_data.yml` 的隐藏目录路径不要漏传。
2. **开启 GitHub Pages（或绑定 Cloudflare Pages / Vercel）**
   - 在 GitHub 仓库进入 `Settings → Pages`，Source 选择 `Deploy from a branch`，Branch 选 `main` / `/ (root)` 保存即可。
   - 保存后约 1 分钟会生成一个可直接访问的 HTTPS 链接。
3. **手动试跑一次定时任务**
   - 进入仓库 `Actions → Update K-Fashion Data Daily → Run workflow`：
     - 可先填 `lewkin` 单独测试 JSON 接口抓取（最快、最稳定）；
     - 也可留空直接跑全量（`lewkin` + `musinsa`）。
   - 如果某个网站某天改版或触发反爬，脚本会自动**保留上一次的旧数据**并在 `lastStatus` 记录原因，不会把你的页面刷空。

## 本地预览注意

`index.html` 现在使用 `fetch('./data.json')` 加载数据，**不要直接双击用 `file://` 打开**，否则浏览器会拦截本地 JSON 读取。本地测试可在目录内运行：

```bash
python3 -m http.server 8000
```

然后浏览器访问 `http://localhost:8000`。

## 后续扩展提示

- **接入其余 4 个站点**：在 `scripts/update_kfashion.py` 的 `FETCHERS` 字典里补齐 `wconcept`、`codibook`、`yesstyle`、`zigzag_ably` 即可。
- **防止外链图片失效**：如果以后发现某个电商的图片 URL 会过期或防盗链，可在抓取函数里把图片下载压缩到 `assets/` 目录，并在 workflow 里把 `git add data.json` 改为 `git add data.json assets/`。
