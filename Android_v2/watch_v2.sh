#!/usr/bin/env bash
# 사용: watch_v2.sh <결과폴더명> — 진행 줄 출력 + 러너가 죽었으면 이어서 재시작. ALL DONE 이면 종료.
NAME=$1
OUT=/c/Users/kjjung/IdeaProjects/MobileTestcode/test_results/$NAME
seen=$(wc -l < $OUT/progress.txt 2>/dev/null || echo 0)
dead=0
while true; do
  n=$(wc -l < $OUT/progress.txt)
  if [ "$n" -gt "$seen" ]; then sed -n "$((seen+1)),${n}p" $OUT/progress.txt; seen=$n; fi
  grep -q "ALL DONE" $OUT/progress.txt && { echo "WATCH: 전체 완료"; exit 0; }
  alive=$(powershell -NoProfile -Command "(Get-CimInstance Win32_Process | Where-Object { \$_.Name -in 'python.exe','bash.exe' -and \$_.CommandLine -match '$NAME' -and \$_.CommandLine -notmatch 'watch_v2.sh' }).Count" 2>/dev/null | tr -d '\r ')
  alive2=$(powershell -NoProfile -Command "(Get-CimInstance Win32_Process | Where-Object { \$_.Name -eq 'python.exe' -and \$_.CommandLine -match 'Android_v2' }).Count" 2>/dev/null | tr -d '\r ')
  if [ "${alive:-0}" = "0" ] && [ "${alive2:-0}" = "0" ]; then
    dead=$((dead+1))
    if [ $dead -ge 2 ]; then
      echo "WATCH: 러너 프로세스 없음 → 이어서 재시작 $(date +%T)"
      echo "[$(date +%T)] 러너 중단 감지 → 재시작" >> $OUT/progress.txt; seen=$((seen+1))
      powershell -NoProfile -Command "Start-Process -FilePath 'C:\Program Files\Git\usr\bin\bash.exe' -ArgumentList '-l','/c/Users/kjjung/IdeaProjects/MobileTestcode/Android_v2/run_v2.sh','$NAME' -WindowStyle Hidden" >/dev/null 2>&1
      dead=0; sleep 30
    fi
  else dead=0; fi
  sleep 60
done
