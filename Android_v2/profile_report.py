"""v2 실측 프로파일(profile.tsv) 요약: 사용법 python Android_v2/profile_report.py test_results/<폴더>/profile.tsv"""
import collections, sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1], encoding="utf-8") if l.strip()]
rows = [r for r in rows if len(r) >= 5 and r[3].replace(".", "", 1).isdigit()]  # 줄바꿈이 섞인 이전 기록 줄 제외
by_kind = collections.Counter(); cnt_kind = collections.Counter()
slow_fail = collections.defaultdict(lambda: [0, 0.0, ""]); sleeps = collections.defaultdict(lambda: [0, 0.0])
for r in rows:
    test, where, kind, sec, result = r[:5]; sec = float(sec); extra = r[5] if len(r) > 5 else ""
    key = kind if kind == "sleep" else f"{kind}:{'ok' if result in ('found', 'empty') and kind == 'find_elements' or result == 'found' else 'miss'}"
    by_kind[key] += sec; cnt_kind[key] += 1
    if kind == "sleep":
        sleeps[where][0] += 1; sleeps[where][1] += sec
    else:
        k = (where, kind, result); slow_fail[k][0] += 1; slow_fail[k][1] += sec; slow_fail[k][2] = extra
print("== 유형별 합계")
for k, v in by_kind.most_common(): print(f"{k:24} {cnt_kind[k]:5}회 {v/60:6.1f}분")
print("\n== 느린 find (3초 이상) 상위 40 위치")
for (w, k, res), (n, s, e) in sorted(slow_fail.items(), key=lambda x: -x[1][1])[:40]:
    print(f"{w:28} {k:13} {res:22} {n:3}회 {s:6.0f}s  {e[:50]!r}")
print("\n== sleep 상위 30 위치")
for w, (n, s) in sorted(sleeps.items(), key=lambda x: -x[1][1])[:30]:
    print(f"{w:28} {n:4}회 {s:6.0f}s")
