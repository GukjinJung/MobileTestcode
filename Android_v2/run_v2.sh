#!/usr/bin/env bash
# v2 회귀 실행 (독립 프로세스로 실행). 사용: run_v2.sh <결과폴더명> [파일...]
# 이어서 수행: 같은 인자로 재실행 → .done 있는 파일은 건너뜀
export PATH="/usr/bin:/mingw64/bin:$PATH"
cd /c/Users/kjjung/IdeaProjects/MobileTestcode || exit 1
OUT=test_results/$1; shift
FILES=${*:-IntroScreen PlaceMainView PlaceMainView_Email PlaceSetting User}
mkdir -p $OUT
export V2_PROFILE=$OUT/profile.tsv  # 느린 find / sleep 실측 기록 (base.py)
{ echo "start: $(date '+%F %T')"; adb devices; curl -s -m 5 http://localhost:4723/wd/hub/status; echo; } >> $OUT/env.txt 2>&1
for f in $FILES; do
  [ -f $OUT/$f.done ] && { echo "[$(date +%T)] $f 건너뜀(완료됨)" >> $OUT/progress.txt; continue; }
  echo "[$(date +%T)] $f 시작" >> $OUT/progress.txt
  PYTHONIOENCODING=utf-8 python -m pytest Android_v2/$f.py -p no:cacheprovider -rA -s \
    -o junit_logging=all -o junit_family=xunit1 --junitxml=$OUT/$f.xml > $OUT/$f.log 2>&1 < /dev/null
  rc=$?
  echo "[$(date +%T)] $f 종료 (exit $rc) - $(tail -1 $OUT/$f.log)" >> $OUT/progress.txt
  tail -1 $OUT/$f.log | grep -qE "passed|failed" && touch $OUT/$f.done
done
echo "end: $(date '+%F %T')" >> $OUT/env.txt
echo "ALL DONE" >> $OUT/progress.txt
