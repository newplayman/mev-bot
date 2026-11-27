#!/bin/bash
# Parallel ranged download of one URL, emitted to stdout in order. usage: pstream.sh URL SIZE CHUNK PAR TMPDIR
URL=$1; SIZE=$2; CHUNK=$3; PAR=$4; T=$5
n=$(( (SIZE + CHUNK - 1) / CHUNK ))
fetch() {
  local i=$1 s=$(( $1 * CHUNK )) e
  e=$(( s + CHUNK - 1 )); [ $e -ge $SIZE ] && e=$(( SIZE - 1 ))
  for a in $(seq 1 20); do
    if curl -sf --connect-timeout 20 --speed-limit 1000000 --speed-time 60 -r $s-$e -o $T/c$i.part "$URL" \
       && [ "$(stat -c%s $T/c$i.part)" -eq $(( e - s + 1 )) ]; then mv $T/c$i.part $T/c$i; return 0; fi
    echo "retry chunk $i attempt $a" >&2; sleep $(( a * 5 ))
  done
  touch $T/fail$i
}
next=0
for (( i=0; i<n; i++ )); do
  while [ $next -lt $n ] && [ $next -lt $(( i + PAR )) ]; do fetch $next & next=$(( next + 1 )); done
  while [ ! -f $T/c$i ]; do
    ls $T/fail* >/dev/null 2>&1 && { echo "FATAL chunk failed" >&2; exit 1; }
    sleep 0.2
  done
  cat $T/c$i || exit 1; rm -f $T/c$i
  echo "$(date -u +%FT%TZ) chunk $((i+1))/$n" > $T/progress.$(basename "$URL")
done
wait
