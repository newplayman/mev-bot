# S3 RU watchdog log (head/tail)
```
2026-09-30T13:24:31Z start base=28123 stop_at=270000 cap=300000 runtime_s=23733.0 no_signal=False
2026-09-30T13:24:31Z day_total=28123 rate10m=0/h remaining_s=23729 projected=28123 trigger=None
2026-09-30T14:14:31Z day_total=236742 rate10m=216396/h remaining_s=20729 projected=290841 trigger=None
2026-09-30T14:15:31Z day_total=240641 rate10m=220692/h remaining_s=20669 projected=295814 trigger=None
2026-09-30T14:16:31Z day_total=244685 rate10m=221916/h remaining_s=20609 projected=300164 trigger=projection>300k
2026-09-30T14:16:31Z TRIGGER projection>300k: SIGTERM 1667459
```
