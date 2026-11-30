# Preliminary live verification on 2026-11-30

On runner packaging revision `f453a94a0f50b94a01e04070c9655544e246cc76`,
the installed managed dataset fetch passed the normal and ignore-list
scenarios. Normal fetch returned JSON on stdout and progress on stderr.
The ignore-list fetch reported the visible entry, suppressed the silent
entry, and excluded both tasks. The invalid source produced a nonzero exit
without a successful-save message.

The preliminary trial also reported two simultaneously healthy namespaces
and a successful runner refresh. The source report did not supply namespace
UIDs or exact overlap times for this record.

At `3fd52409db2b87c20bb1c7d29861b465091e1982`, the focused live run
reported 13 passing tests. These observations apply to their cited
revisions. The final parallel admission and overflow drills, and full
supervised acceptance on the integrated candidate, require separate
results tied to the tested SHA.
