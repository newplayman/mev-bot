#!/bin/bash
# usage: detach.sh <logfile> <cmd...>   — fork + setsid + nohup; prints child PID (session survives parent exit)
LOG="$1"; shift
exec perl -MPOSIX -e '$l=shift; $p=fork(); die "fork" unless defined $p; if($p){print "$p\n"; exit 0} POSIX::setsid(); $SIG{HUP}="IGNORE"; open STDIN,"<","/dev/null"; open STDOUT,">>",$l; open STDERR,">&STDOUT"; exec @ARGV or die "exec"' "$LOG" "$@"
