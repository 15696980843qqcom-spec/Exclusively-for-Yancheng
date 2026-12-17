#!/usr/bin/env python3
"""
韩版衣服风格导航 · 每日自动更新脚本

功能：
1. 读取现有 data.json 作为底稿（任意单站抓取失败时自动保留旧数据，绝不把页面刷空）。
2. 优先通过公开 JSON 接口抓取（示例：LEWKIN Shopify 集合接口）。
3. 对依赖 JS 渲染的站点使用 Playwright 无头浏览器抓取（示例：MUSINSA USA 热销榜）。
4. 其余站点保留扩展钩子，按需逐步补齐。

用法：
    python scripts/update_kfashion.py
    python scripts/update_kfashion.py --only lewkin
    python scripts/update_kfashion.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data.json"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def fetch_lewkin(limit: int = 5) -> dict[str, Any]:
    """通过 LEWKIN（Shopify 架构）的公开集合 JSON 接口获取最新爆款。"""
    url = f"https://lewkin.com/collections/korean-street-fashion/products.json?limit={limit}"
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=20,
    )
    resp.raise_for_status()
    products = resp.json().get("products", [])
    slides = []
    curated_links = []

    for prod in products:
        title = (prod.get("title") or "").strip()
        handle = (prod.get("handle") or "").strip()
        images = prod.get("images") or []
        variants = prod.get("variants") or []
        if not title or not handle or not images:
            continue

        img_url = images[0].get("src", "")
        product_url = f"https://lewkin.com/products/{handle}"
        price = variants[0].get("price") if variants else None
        price_text = f" (${price})" if price else ""

        slides.append(
            {
                "image": img_url,
                "label": f"爆款：{title}{price_text}",
                "cta": "直达商品页",
                "url": product_url,
            }
        )
        if len(curated_links) < 3:
            curated_links.append({"label": title[:28], "url": product_url})

    if not slides:
        raise ValueError("LEWKIN 返回空商品列表")

    return {
        "slides": slides,
        "curatedLinks": curated_links,
        "curatedSummary": f"已于 {utc_today()} 自动同步街头专区最新 {len(slides)} 款热门单品（含价格与直达链接）。",
    }


def fetch_musinsa(limit: int = 4) -> dict[str, Any]:
    """使用 Playwright 无头浏览器抓取 MUSINSA USA 每日热销榜。"""
    from playwright.sync_api import sync_playwright

    target_url = "https://global.musinsa.com/us/trending/items"
    items: list[dict[str, str]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=USER_AGENT,
            locale="en-US",
            viewport={"width": 1440, "height": 900},
        )
        page = context.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(4500)

        # 多组宽松选择器兼容前端改版，只提取包含商品图片的有效链接
        candidates = page.evaluate(
            """(limit) => {
                const results = [];
                const seen = new Set();
                const anchors = Array.from(document.querySelectorAll('a[href*="/products/"]'));
                for (const a of anchors) {
                    const href = a.href;
                    if (!href || seen.has(href)) continue;
                    const img = a.querySelector('img');
                    if (!img) continue;
                    const src = img.currentSrc || img.getAttribute('src') || '';
                    if (!src || src.startsWith('data:')) continue;
                    const text = (a.innerText || img.getAttribute('alt') || '').replace(/\\s+/g, ' ').trim();
                    seen.add(href);
                    results.push({
                        url: href,
                        image: src,
                        title: text.slice(0, 60) || 'MUSINSA 热销单品'
                    });
                    if (results.length >= limit) break;
                }
                return results;
            }""",
            limit,
        )
        browser.close()

    for idx, c in enumerate(candidates, 1):
        items.append(
            {
                "image": c["image"],
                "label": f"热销 TOP {idx}：{c['title']}",
                "cta": "直达商品页",
                "url": c["url"],
            }
        )

    if not items:
        raise ValueError("MUSINSA 未提取到有效热销商品卡片（可能页面结构变动或触发验证）")

    return {
        "slides": items,
        "curatedLinks": [
            {"label": "每日更新热销榜", "url": target_url},
            {"label": "美国站主页", "url": "https://global.musinsa.com/us/main"},
        ],
        "curatedSummary": f"已于 {utc_today()} 自动同步 Global Trending 热门榜单前 {len(items)} 款单品。",
    }


# 注册各平台的更新函数；暂未接入的平台会自动保留 data.json 中的现有数据
FETCHERS = {
    "lewkin": fetch_lewkin,
    "musinsa": fetch_musinsa,
    # 后续按需补齐：
    # "wconcept": fetch_wconcept,
    # "codibook": fetch_codibook,
    # "yesstyle": fetch_yesstyle,
    # "zigzag_ably": fetch_zigzag_ably,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="更新 kfashion 导航站 data.json")
    parser.add_argument("--only", help="仅更新指定平台 id（如 lewkin 或 musinsa）")
    parser.add_argument("--dry-run", action="store_true", help="仅打印结果，不写入 data.json")
    args = parser.parse_args()

    if not DATA_PATH.exists():
        print(f"错误：找不到 {DATA_PATH}", file=sys.stderr)
        return 1

    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    platforms = payload.get("platforms", [])
    today = utc_today()
    updated_any = False

    for entry in platforms:
        pid = entry.get("id")
        if args.only and pid != args.only:
            continue
        fetcher = FETCHERS.get(pid)
        if not fetcher:
            print(f"[skip] {pid}: 暂未配置自动抓取，保留现有精选数据")
            continue

        print(f"[fetch] {pid} ...")
        try:
            patch = fetcher()
            entry["slides"] = patch["slides"]
            if "curatedLinks" in patch:
                entry["curatedLinks"] = patch["curatedLinks"]
            if "curatedSummary" in patch:
                entry["curatedSummary"] = patch["curatedSummary"]
            entry["updatedAt"] = today
            entry["lastStatus"] = "ok"
            updated_any = True
            print(f"  ✓ 成功更新 {len(patch['slides'])} 张轮播卡片")
        except Exception as exc:
            # 单站失败不覆盖旧数据，仅记录状态便于排查
            entry["lastStatus"] = f"fallback: {type(exc).__name__}"
            print(f"  ! 抓取失败，保留旧数据：{exc}", file=sys.stderr)

    if updated_any:
        payload["updatedAt"] = utc_now_iso()

    if args.dry_run:
        print("[dry-run] 未写入 data.json")
        return 0

    DATA_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"已写入 {DATA_PATH}（updatedAt={payload.get('updatedAt')}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
