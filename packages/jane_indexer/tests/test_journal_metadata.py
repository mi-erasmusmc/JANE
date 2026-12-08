import json

from jane_indexer.journal_metadata import (
    JournalMetadata,
    _openalex_part_urls,
    parse_openalex_sources,
)


def _line(issns, issn_l, citedness, works):
    return json.dumps(
        {
            "issn": issns,
            "issn_l": issn_l,
            "works_count": works,
            "summary_stats": {"2yr_mean_citedness": citedness},
        }
    )


def test_parse_openalex_sources_maps_all_issns_and_resolves_collisions():
    lines = [
        _line(["1111-1111", "2222-2222"], "1111-1111", 3.5, 100),
        _line(["2222-2222"], None, 9.0, 10),  # fewer works: loses the collision
        _line(None, "3333-3333", 1.0, 5),
        json.dumps({"issn": ["4444-4444"], "works_count": 1, "summary_stats": {}}),
        "",
    ]
    result = parse_openalex_sources(lines)
    assert result == {"1111-1111": 3.5, "2222-2222": 3.5, "3333-3333": 1.0}


def test_citedness_prefers_issn_over_issn_linking():
    meta = JournalMetadata(issn2citedness={"1111-1111": 2.0, "2222-2222": 7.0})
    assert meta.citedness("1111-1111", "2222-2222") == 2.0
    assert meta.citedness("9999-9999", "2222-2222") == 7.0
    assert meta.citedness("", "") is None


def test_openalex_part_urls():
    manifest = {
        "files": [{"url": "s3://openalex/data/jsonl/sources/updated_date=2026-02-09/part_0000.gz"}]
    }
    assert _openalex_part_urls(manifest) == [
        "https://openalex.s3.amazonaws.com/data/jsonl/sources/updated_date%3D2026-02-09/part_0000.gz"
    ]
