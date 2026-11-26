"""Compare NEW JANE (local Tantivy index) with OLD JANE (live SOAP service) on recent PubMed articles.

Samples random PubMed articles with abstracts (EDAT in the last N days), asks both systems for
journal suggestions from title+abstract, and reports where the article's true journal ranks.

Usage (scipy is only needed for the paired tests):
    uv run --with scipy python -m tests.parity.compare_live --index index-2026-10 \
        --out tests/parity/results --n 400 --days 90
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import random
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
SOAP_URL = (
    "http://jane.biosemantics.org:8080/JaneServer/services/"
    "JaneSOAPServer.JaneSOAPServerHttpSoap11Endpoint/"
)
MAX_RANK = 100
MISS = MAX_RANK + 1
NS = {"ns": "http://jane.erasmusmc.org", "ax": "http://dataClasses.jane.erasmusmc.org/xsd"}


def _get(url: str, params: dict, retries: int = 5) -> bytes:
    data = urllib.parse.urlencode(params).encode()
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=120) as r:
                return r.read()
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def _eutils(endpoint: str, params: dict, api_key: str | None) -> bytes:
    if api_key:
        params = {**params, "api_key": api_key}
    time.sleep(0.11 if api_key else 0.35)
    return _get(EUTILS + endpoint, params)


# ---- PubMed sampling ---------------------------------------------------------------------------


def sample_pmids(n: int, days: int, seed: int, api_key: str | None) -> list[str]:
    """Uniform sample over all abstract-bearing articles by EDAT in the last `days` days.

    Counts per day, draws global indices, then fetches each day's ID list (always < 10k).
    """
    today = dt.date.today()
    per_day: list[tuple[dt.date, int]] = []
    for i in range(1, days + 1):
        day = today - dt.timedelta(days=i)
        d = day.strftime("%Y/%m/%d")
        root = ET.fromstring(
            _eutils(
                "esearch.fcgi",
                {"db": "pubmed", "term": f'hasabstract AND "{d}"[EDAT]', "rettype": "count"},
                api_key,
            )
        )
        per_day.append((day, int(root.findtext("Count") or 0)))
    total = sum(c for _, c in per_day)
    rng = random.Random(seed)
    picks = sorted(rng.sample(range(total), min(n * 2, total)))  # oversample for filtering losses
    pmids: list[str] = []
    offset = 0
    pi = 0
    for day, count in per_day:
        wanted = []
        while pi < len(picks) and picks[pi] < offset + count:
            wanted.append(picks[pi] - offset)
            pi += 1
        offset += count
        if not wanted:
            continue
        d = day.strftime("%Y/%m/%d")
        root = ET.fromstring(
            _eutils(
                "esearch.fcgi",
                {
                    "db": "pubmed",
                    "term": f'hasabstract AND "{d}"[EDAT]',
                    "retmax": 9999,
                    "sort": "pub_date",
                },
                api_key,
            )
        )
        ids = [e.text for e in root.findall("./IdList/Id")]
        pmids.extend(ids[w] for w in wanted if w < len(ids))
    rng.shuffle(pmids)
    return pmids


def fetch_articles(pmids: list[str], api_key: str | None) -> list[dict]:
    articles = []
    for i in range(0, len(pmids), 100):
        root = ET.fromstring(
            _eutils(
                "efetch.fcgi",
                {"db": "pubmed", "id": ",".join(pmids[i : i + 100]), "retmode": "xml"},
                api_key,
            )
        )
        for art in root.findall("./PubmedArticle"):
            cit = art.find("MedlineCitation")
            title = "".join(cit.find("./Article/ArticleTitle").itertext()).strip()
            abstract = " ".join(
                "".join(e.itertext()).strip() for e in cit.findall("./Article/Abstract/AbstractText")
            )
            if not abstract:
                continue
            j = cit.find("./Article/Journal")
            issns = [e.text for e in j.findall("ISSN") if e.text]
            link = cit.findtext("./MedlineJournalInfo/ISSNLinking")
            if link:
                issns.append(link)
            articles.append(
                {
                    "id": cit.findtext("PMID"),
                    "text": f"{title} {abstract}",
                    "true_journal": j.findtext("Title") or "",
                    "true_journal_abbr": j.findtext("ISOAbbreviation") or "",
                    "true_issns": sorted(set(issns)),
                    "nlm_id": cit.findtext("./MedlineJournalInfo/NlmUniqueID") or "",
                }
            )
    return articles


# ---- Old JANE (live SOAP) ----------------------------------------------------------------------


def _soap_envelope(text: str) -> bytes:
    esc = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
        'xmlns:jan="http://jane.erasmusmc.org"><soapenv:Body><jan:getJournals>'
        f"<jan:text>{esc}</jan:text><jan:filterString></jan:filterString>"
        "</jan:getJournals></soapenv:Body></soapenv:Envelope>"
    ).encode()


def old_jane_journals(text: str, cache_path: str) -> list[dict]:
    if os.path.exists(cache_path):
        with open(cache_path, "rb") as fh:
            raw = fh.read()
    else:
        req = urllib.request.Request(
            SOAP_URL,
            data=_soap_envelope(text),
            headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": "urn:getJournals"},
        )
        last_exc: Exception | None = None
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    raw = r.read()
                break
            except Exception as exc:
                last_exc = exc
                time.sleep(5 * (attempt + 1))
        else:
            raise RuntimeError(f"Old JANE failed: {last_exc}")
        with open(cache_path, "wb") as fh:
            fh.write(raw)
        time.sleep(1.0)
    root = ET.fromstring(raw)
    out = []
    for r in root.iter("{http://jane.erasmusmc.org}return"):
        out.append(
            {
                "name": r.findtext("ax:name", default="", namespaces=NS) or "",
                "issn": r.findtext("ax:issn", default="", namespaces=NS) or "",
                "abbr": r.findtext("ax:journalAbbr", default="", namespaces=NS) or "",
            }
        )
    return out[:MAX_RANK]


# ---- New JANE ----------------------------------------------------------------------------------


def new_jane_journals(service, text: str) -> list[dict]:
    from jane_core.filters import Filters

    return [
        {"name": j.name, "issn": j.issn, "abbr": j.journalabbr}
        for j in service.suggest_journals(text, Filters())[:MAX_RANK]
    ]


# ---- Matching and metrics ----------------------------------------------------------------------


def norm_title(s: str) -> str:
    s = re.sub(r"\(.*?\)", " ", s.lower())
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"^the ", "", s)


def norm_issn(s: str) -> str:
    return re.sub(r"[^0-9X]", "", s.upper())


def true_rank(article: dict, predicted: list[dict]) -> int:
    issns = {norm_issn(i) for i in article["true_issns"]}
    titles = {norm_title(article["true_journal"]), norm_title(article["true_journal_abbr"])} - {""}
    for rank, p in enumerate(predicted, 1):
        p_issns = {norm_issn(x) for x in re.split(r"[ ,;/]+", p["issn"]) if x}
        if issns & p_issns or titles & {norm_title(p["name"]), norm_title(p["abbr"])}:
            return rank
    return MISS


def summarize(ranks: list[int]) -> dict:
    import random as _r

    n = len(ranks)
    rr = [1 / r if r <= MAX_RANK else 0.0 for r in ranks]
    rng = _r.Random(1)

    def hit(k):
        return sum(r <= k for r in ranks) / n

    def boot(vals):
        means = sorted(sum(rng.choices(vals, k=n)) / n for _ in range(2000))
        return means[50], means[1949]

    out = {"n": n, "mrr": sum(rr) / n, "mrr_ci": boot(rr)}
    for k in (1, 5, 10, 50, 100):
        v = [1.0 if r <= k else 0.0 for r in ranks]
        out[f"top{k}"] = hit(k)
        out[f"top{k}_ci"] = boot(v)
    found = [r for r in ranks if r <= MAX_RANK]
    out["median_rank_when_found"] = sorted(found)[len(found) // 2] if found else None
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--index", required=True)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "results"))
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--min-doc-freq", type=int, default=5)
    ap.add_argument("--api-key", default=os.environ.get("NCBI_API_KEY"))
    args = ap.parse_args()

    import tantivy
    from jane_core.search_service import SearchService

    os.makedirs(os.path.join(args.out, "old_cache"), exist_ok=True)
    sample_path = os.path.join(args.out, "sample.json")
    if os.path.exists(sample_path):
        articles = json.load(open(sample_path))
    else:
        pmids = sample_pmids(args.n, args.days, args.seed, args.api_key)
        articles = fetch_articles(pmids, args.api_key)[: args.n]
        json.dump(articles, open(sample_path, "w"), indent=1)
    print(f"{len(articles)} articles sampled")

    service = SearchService(tantivy.Index.open(args.index), min_doc_freq=args.min_doc_freq)
    rows, baseline = [], []
    for i, a in enumerate(articles, 1):
        cache = os.path.join(args.out, "old_cache", f"{a['id']}.xml")
        try:
            old = old_jane_journals(a["text"], cache)
        except Exception as exc:
            print(f"[{i}] old JANE failed for {a['id']}: {exc}")
            continue
        new = new_jane_journals(service, a["text"])
        r_old, r_new = true_rank(a, old), true_rank(a, new)
        rows.append(
            {
                "pmid": a["id"],
                "true_journal": a["true_journal"],
                "rank_old": r_old,
                "rank_new": r_new,
                "top10_overlap": len({p["name"] for p in old[:10]} & {p["name"] for p in new[:10]})
                / 10,
                "n_old": len(old),
                "n_new": len(new),
            }
        )
        baseline.append(
            {
                "id": a["id"],
                "text": a["text"],
                "true_journal": a["true_journal"],
                "old_journals": [p["name"] for p in old[:10]],
            }
        )
        if i % 20 == 0:
            print(f"{i}/{len(articles)}")

    with open(os.path.join(args.out, "per_article.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    json.dump(baseline, open(os.path.join(args.out, "live_baseline.json"), "w"), indent=1)

    s_old = summarize([r["rank_old"] for r in rows])
    s_new = summarize([r["rank_new"] for r in rows])
    overlap = sorted(r["top10_overlap"] for r in rows)
    lines = [f"# JANE old vs new ({len(rows)} articles, EDAT last {args.days} days)\n"]
    lines.append("| metric | old | new |\n|---|---|---|")
    for key in ("top1", "top5", "top10", "top50", "top100", "mrr"):
        fmt = lambda s: f"{s[key]:.3f} ({s[key + '_ci'][0]:.3f}-{s[key + '_ci'][1]:.3f})"  # noqa: E731
        lines.append(f"| {key} | {fmt(s_old)} | {fmt(s_new)} |")
    lines.append(
        f"| median rank when found | {s_old['median_rank_when_found']} "
        f"| {s_new['median_rank_when_found']} |"
    )
    lines.append(f"\nMedian top-10 journal overlap: {overlap[len(overlap) // 2]:.2f}")
    miss_both = sum(r["rank_old"] == MISS and r["rank_new"] == MISS for r in rows)
    lines.append(f"True journal absent from both lists: {miss_both}/{len(rows)}")
    try:
        from scipy.stats import binomtest, wilcoxon

        b = sum(r["rank_old"] <= 10 < r["rank_new"] for r in rows)
        c = sum(r["rank_new"] <= 10 < r["rank_old"] for r in rows)
        p_mc = binomtest(b, b + c, 0.5).pvalue if b + c else 1.0
        diffs = [r["rank_old"] - r["rank_new"] for r in rows]
        p_w = wilcoxon(diffs).pvalue if any(diffs) else 1.0
        lines.append(
            f"McNemar exact (top-10; old-only={b}, new-only={c}): p={p_mc:.4f}\n"
            f"Wilcoxon on ranks (misses = {MISS}): p={p_w:.4f}"
        )
    except ImportError:
        lines.append("(scipy not installed; paired tests skipped)")
    report = "\n".join(lines)
    open(os.path.join(args.out, "summary.md"), "w").write(report + "\n")
    print(report)


if __name__ == "__main__":
    main()
