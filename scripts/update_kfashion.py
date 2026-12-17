#!/usr/bin/env python3
"""
韩版衣服风格导航 · 6 大平台每日自动更新脚本

功能：
1. 读取现有 data.json 作为底稿（任意单站抓取失败或触发反爬时自动保留旧数据，绝不把页面刷空）。
2. LEWKIN 优先通过 Shopify 公开 JSON 接口抓取（最快、最稳定）。
3. 其余 5 个站点（MUSINSA USA、W Concept、Codibook、YesStyle、Zigzag）共用同一个
   Playwright 无头浏览器实例依次抓取，节省 GitHub Actions 运行时间。

用法：
    python scripts/update_kfashion.py
    python scripts/update_kfashion.py --only wconcept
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


def _extract_cards_via_playwright(
    browser: Any,
    urls: list[str],
    href_patterns: list[str],
    limit: int = 4,
    wait_ms: int = 4500,
    locale: str = "en-US",
    default_title: str = "热门单品",
) -> tuple[list[dict[str, str]], str]:
    """通用的 Playwright 卡片提取器：依次尝试候选 URL，返回有效带图商品列表。"""
    context = browser.new_context(
        user_agent=USER_AGENT,
        locale=locale,
        viewport={"width": 1440, "height": 900},
    )
    page = context.new_page()
    try:
        last_err = ""
        for target_url in urls:
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(wait_ms)
                # 轻滚一屏以触发图片懒加载
                page.evaluate("window.scrollBy(0, 700)")
                page.wait_for_timeout(1500)

                candidates = page.evaluate(
                    """({ patterns, limit, defaultTitle }) => {
                        const results = [];
                        const seenHref = new Set();
                        const seenImg = new Set();
                        const anchors = Array.from(document.querySelectorAll('a[href]'));
                        for (const a of anchors) {
                            const href = a.href || '';
                            if (!href || seenHref.has(href)) continue;
                            if (!patterns.some((p) => href.includes(p))) continue;

                            const img = a.querySelector('img');
                            if (!img) continue;
                            const src = (
                                img.currentSrc ||
                                img.getAttribute('src') ||
                                img.getAttribute('data-src') ||
                                img.getAttribute('data-original') ||
                                ''
                            ).trim();
                            if (!src || src.startsWith('data:') || !src.startsWith('http')) continue;
                            if (seenImg.has(src)) continue;

                            // 过滤极小的图标/占位图
                            const rect = img.getBoundingClientRect();
                            if (rect.width > 0 && rect.width < 60) continue;
                            if (rect.height > 0 && rect.height < 60) continue;

                            const rawText = (a.innerText || img.getAttribute('alt') || '')
                                .replace(/\\s+/g, ' ')
                                .trim();
                            seenHref.add(href);
                            seenImg.add(src);
                            results.push({
                                url: href,
                                image: src,
                                title: rawText.slice(0, 56) || defaultTitle,
                            });
                            if (results.length >= limit) break;
                        }
                        return results;
                    }""",
                    {
                        "patterns": href_patterns,
                        "limit": limit,
                        "defaultTitle": default_title,
                    },
                )
                if candidates:
                    return candidates, target_url
            except Exception as exc:
                last_err = str(exc)
                continue
        raise ValueError(last_err or "未提取到有效带图商品卡片（可能页面改版或触发反爬验证）")
    finally:
        context.close()


def _to_slides(
    candidates: list[dict[str, str]],
    prefix: str,
    cta: str = "直达商品页",
) -> list[dict[str, str]]:
    return [
        {
            "image": c["image"],
            "label": f"{prefix} {idx}：{c['title']}",
            "cta": cta,
            "url": c["url"],
        }
        for idx, c in enumerate(candidates, 1)
    ]


def fetch_lewkin(limit: int = 5) -> dict[str, Any]:
    """LEWKIN（Shopify 架构）：通过公开集合 JSON 接口获取最新爆款。"""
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


def fetch_musinsa(browser: Any, limit: int = 4) -> dict[str, Any]:
    """MUSINSA USA：抓取每日热销榜。"""
    candidates, used_url = _extract_cards_via_playwright(
        browser,
        urls=[
            "https://global.musinsa.com/us/trending/items",
            "https://global.musinsa.com/us/trending",
        ],
        href_patterns=["/products/"],
        limit=limit,
        default_title="MUSINSA 热销单品",
    )
    return {
        "slides": _to_slides(candidates, "热销 TOP", "直达商品页"),
        "curatedLinks": [
            {"label": "每日更新热销榜", "url": used_url},
            {"label": "美国站主页", "url": "https://global.musinsa.com/us/main"},
        ],
        "curatedSummary": f"已于 {utc_today()} 自动同步 Global Trending 热门榜单前 {len(candidates)} 款单品。",
    }


def fetch_wconcept(browser: Any, limit: int = 4) -> dict[str, Any]:
    """W Concept：抓取韩国设计师品牌热门单品。"""
    candidates, used_url = _extract_cards_via_playwright(
        browser,
        urls=[
            "https://www.wconcept.com/best-sellers",
            "https://www.wconcept.com/",
        ],
        href_patterns=["/product/"],
        limit=limit,
        default_title="W Concept 设计师单品",
    )
    return {
        "slides": _to_slides(candidates, "精选 TOP", "直达商品页"),
        "curatedLinks": [
            {"label": "站内热销榜入口", "url": used_url},
            *[{"label": c["title"][:24], "url": c["url"]} for c in candidates[:2]],
        ],
        "curatedSummary": f"已于 {utc_today()} 自动同步 W Concept 热门设计师单品前 {len(candidates)} 款。",
    }


def fetch_codibook(browser: Any, limit: int = 4) -> dict[str, Any]:
    """Codibook：抓取热门整套穿搭 / 单品图。"""
    candidates, used_url = _extract_cards_via_playwright(
        browser,
        urls=[
            "https://codibook.net/collection",
            "https://en.codibook.net/",
        ],
        href_patterns=["/codi/", "/item/", "/collection/"],
        limit=limit,
        default_title="Codibook 热门穿搭",
    )
    return {
        "slides": _to_slides(candidates, "热门穿搭", "查看穿搭"),
        "curatedLinks": [
            {"label": "热门穿搭合集", "url": used_url},
            {"label": "Codibook 英文站", "url": "https://en.codibook.net/"},
        ],
        "curatedSummary": f"已于 {utc_today()} 自动同步 Codibook 最新 {len(candidates)} 套热门穿搭。",
    }


def fetch_yesstyle(browser: Any, limit: int = 4) -> dict[str, Any]:
    """YesStyle：抓取韩流女装 / K-Pop 热门单品。"""
    candidates, used_url = _extract_cards_via_playwright(
        browser,
        urls=[
            "https://www.yesstyle.com/zh_CN/c/korean-fashion-women",
            "https://www.yesstyle.com/en/kpop-outfits",
        ],
        href_patterns=["info.html", "/pid."],
        limit=limit,
        locale="zh-CN",
        default_title="YesStyle 韩风单品",
    )
    return {
        "slides": _to_slides(candidates, "韩风热卖", "直达商品页"),
        "curatedLinks": [
            {"label": "韩流女装专区", "url": used_url},
            {"label": "K-Pop 热销穿搭", "url": "https://www.yesstyle.com/en/kpop-outfits"},
        ],
        "curatedSummary": f"已于 {utc_today()} 自动同步 YesStyle 热门单品前 {len(candidates)} 款。",
    }


def fetch_zigzag_ably(browser: Any, limit: int = 4) -> dict[str, Any]:
    """Zigzag / ABLY：抓取韩国本土热门单品（遇地域/反爬拦截时自动保留旧数据）。"""
    candidates, used_url = _extract_cards_via_playwright(
        browser,
        urls=[
            "https://store.zigzag.kr/catalog/ranking",
            "https://zigzag.kr/",
        ],
        href_patterns=["/catalog/products/"],
        limit=limit,
        locale="ko-KR",
        default_title="Zigzag 韩国本土热卖",
    )
    return {
        "slides": _to_slides(candidates, "本土 TOP", "直达商品页"),
        "curatedLinks": [
            {"label": "Zigzag 排行榜入口", "url": used_url},
            *[{"label": c["title"][:24], "url": c["url"]} for c in candidates[:2]],
        ],
        "curatedSummary": f"已于 {utc_today()} 自动同步 Zigzag 韩国本土热门前 {len(candidates)} 款。",
    }


BROWSER_FETCHERS = {
    "musinsa": fetch_musinsa,
    "wconcept": fetch_wconcept,
    "codibook": fetch_codibook,
    "yesstyle": fetch_yesstyle,
    "zigzag_ably": fetch_zigzag_ably,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="更新 kfashion 导航站 data.json")
    parser.add_argument("--only", help="仅更新指定平台 id（如 lewkin / musinsa / wconcept / codibook / yesstyle / zigzag_ably）")
    parser.add_argument("--dry-run", action="store_true", help="仅打印结果，不写入 data.json")
    args = parser.parse_args()

    if not DATA_PATH.exists():
        print(f"错误：找不到 {DATA_PATH}", file=sys.stderr)
        return 1

    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    platforms = payload.get("platforms", [])
    today = utc_today()
    updated_any = False

    def apply_patch(entry: dict[str, Any], patch: dict[str, Any]) -> None:
        nonlocal updated_any
        entry["slides"] = patch["slides"]
        if "curatedLinks" in patch:
            entry["curatedLinks"] = patch["curatedLinks"]
        if "curatedSummary" in patch:
            entry["curatedSummary"] = patch["curatedSummary"]
        entry["updatedAt"] = today
        entry["lastStatus"] = "ok"
        updated_any = True
        print(f"  ✓ 成功更新 {len(patch['slides'])} 张轮播卡片")

    # 1. 先跑无需浏览器的 LEWKIN（JSON 接口）
    for entry in platforms:
        pid = entry.get("id")
        if pid != "lewkin":
            continue
        if args.only and args.only != "lewkin":
            continue
        print("[fetch] lewkin (JSON API) ...")
        try:
            apply_patch(entry, fetch_lewkin())
        except Exception as exc:
            entry["lastStatus"] = f"fallback: {type(exc).__name__}"
            print(f"  ! 抓取失败，保留旧数据：{exc}", file=sys.stderr)

    # 2. 共用一个 Playwright 浏览器实例依次跑其余 5 站
    browser_targets = [
        e for e in platforms
        if e.get("id") in BROWSER_FETCHERS and (not args.only or e.get("id") == args.only)
    ]
    if browser_targets:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for entry in browser_targets:
                    pid = entry["id"]
                    print(f"[fetch] {pid} (Playwright) ...")
                    try:
                        apply_patch(entry, BROWSER_FETCHERS[pid](browser))
                    except Exception as exc:
                        entry["lastStatus"] = f"fallback: {type(exc).__name__}"
                        print(f"  ! 抓取失败，保留旧数据：{exc}", file=sys.stderr)
            finally:
                browser.close()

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
