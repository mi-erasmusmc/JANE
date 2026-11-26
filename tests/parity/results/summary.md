# JANE old vs new (400 articles, EDAT last 90 days)

| metric | old | new |
|---|---|---|
| top1 | 0.180 (0.142-0.217) | 0.170 (0.135-0.207) |
| top5 | 0.345 (0.297-0.393) | 0.345 (0.297-0.393) |
| top10 | 0.443 (0.395-0.490) | 0.455 (0.407-0.505) |
| top50 | 0.600 (0.550-0.650) | 0.598 (0.547-0.645) |
| top100 | 0.600 (0.550-0.645) | 0.598 (0.550-0.642) |
| mrr | 0.263 (0.228-0.300) | 0.253 (0.218-0.289) |
| median rank when found | 4 | 4 |

Median top-10 journal overlap: 0.60
True journal absent from both lists: 143/400
McNemar exact (top-10; old-only=21, new-only=26): p=0.5601
Wilcoxon on ranks (misses = 101): p=0.1434
