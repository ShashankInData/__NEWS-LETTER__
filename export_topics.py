"""
Reels bridge: collect + rank this week's AI stories and export them as reel topic ideas.

Free: uses only the RSS / public API collectors (Reddit, arXiv, HuggingFace, tech blogs).
No Claude/OpenAI calls. Twitter is included only if APIFY_API_TOKEN is set.

Usage:
  python export_topics.py                 # writes to ../topics/
  python export_topics.py --out some/dir --top 20

Output:
  <out>/latest.json   machine-readable list (rank, title, url, source, score, tags, snippet, reel_angle)
  <out>/latest.md     human-readable shortlist to pick a reel topic from
  <out>/YYYY-MM-DD.json  dated copy, so past weeks are kept
"""

import argparse
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

from collectors.reddit import RedditCollector
from collectors.arxiv_hf import ArxivCollector, HuggingFaceCollector
from collectors.tech_blogs import TechBlogCollector
from processing.filter import filter_and_rank

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("ai-pulse.export")

HERE = Path(__file__).resolve().parent

# Which kind of reel suits each source; a hint for the script writer, not a rule.
ANGLES = {
    "tech_blog": "News explainer: what launched, what it does, the catch",
    "reddit": "Community take: what builders are excited or angry about",
    "arxiv": "Paper in 30s: the problem, the trick, the result",
    "huggingface": "Paper in 30s: the problem, the trick, the result",
    "twitter": "Hot take: react to what a known person said",
}


REEL_PRIORITY = {"tech_blog": 0, "reddit": 1, "twitter": 2, "huggingface": 3, "arxiv": 4}


def _clean(text: str, limit: int = 280) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].rsplit(" ", 1)[0] + "…" if len(text) > limit else text


def collect(config: dict) -> list:
    tags = config.get("topic_tags", [])
    src = config.get("sources", {})
    items = []
    collectors = [
        ("reddit", lambda: RedditCollector(src["reddit"], tags) if src.get("reddit") else None),
        ("arxiv", lambda: ArxivCollector(src["arxiv"], tags) if src.get("arxiv") else None),
        ("huggingface", lambda: HuggingFaceCollector(src["huggingface"], tags)
            if src.get("huggingface", {}).get("daily_papers") else None),
        ("tech_blogs", lambda: TechBlogCollector(src["tech_blogs"], tags)
            if src.get("tech_blogs", {}).get("rss_feeds") else None),
    ]
    if os.getenv("APIFY_API_TOKEN") and src.get("twitter"):
        from collectors.twitter import TwitterCollector
        collectors.append(("twitter", lambda: TwitterCollector(src["twitter"], tags, os.getenv("APIFY_API_TOKEN"))))

    for name, make in collectors:
        try:
            c = make()
            if c:
                got = c.collect()
                logger.info(f"{name}: {len(got)} items")
                items.extend(got)
        except Exception as e:  # one broken source must not kill the run
            logger.warning(f"{name}: skipped ({e})")
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent / "topics"))
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()

    load_dotenv(HERE / ".env")
    config = yaml.safe_load((HERE / "config" / "settings.yaml").read_text(encoding="utf-8"))

    raw = collect(config)
    if not raw:
        raise SystemExit("No items collected: check your internet connection.")
    # Rank a wider pool, then order it for reels: launches and community posts
    # make better 30-60s videos than dense papers. Ranker order is kept within each group.
    pool = filter_and_rank(raw, max_items=args.top * 3)
    ranked = sorted(pool, key=lambda it: REEL_PRIORITY.get(it.source, 9))[: args.top]

    topics = []
    for i, it in enumerate(ranked, 1):
        topics.append({
            "rank": i,
            "title": _clean(it.title, 160),
            "url": it.url,
            "source": it.source,
            "where": it.subreddit_or_account,
            "score": it.score,
            "comments": it.comments,
            "published": it.published_at.isoformat() if it.published_at else None,
            "tags": it.tags_matched,
            "snippet": _clean(it.content),
            "reel_angle": ANGLES.get(it.source, "News explainer"),
        })

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    payload = {"generated": datetime.now(timezone.utc).isoformat(), "count": len(topics), "topics": topics}
    for name in ("latest.json", f"{today}.json"):
        (out / name).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [f"# Reel topic ideas — {today}", "", f"{len(topics)} stories from AI Pulse, best first.", ""]
    for t in topics:
        tags = ", ".join(t["tags"][:3]) or "—"
        lines += [
            f"## {t['rank']}. {t['title']}",
            f"- **Source:** {t['source']} ({t['where']}) · score {t['score']} · {t['comments']} comments",
            f"- **Tags:** {tags}",
            f"- **Reel angle:** {t['reel_angle']}",
            f"- **Link:** {t['url']}",
            f"- {t['snippet']}",
            "",
        ]
    (out / "latest.md").write_text("\n".join(lines), encoding="utf-8")
    logger.info(f"Exported {len(topics)} topics to {out}")


if __name__ == "__main__":
    main()
