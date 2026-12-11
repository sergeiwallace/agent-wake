# Terminal transcripts for release 0.1.0

These are the `agent-wake` commands run by hand in a terminal on Linux, from a clean
`uv tool install` of commit `534f10e73f3401435ae0fc4616ceeeeff86c3c9d` into an empty tool
directory. Each command is shown after `$`, followed by its combined stdout and stderr and its
exit status. `$WORK` stands for the scratch directory the run used; the demo commands ran in
`$WORK/demo`, which started empty.

| File | What it shows |
|---|---|
| [install.txt](install.txt) | The clean install from the commit, and the command on `PATH`. |
| [version.txt](version.txt) | `agent-wake --version` prints `agent-wake 0.1.0`, exits 0 and leaves the empty directory empty. |
| [help.txt](help.txt) | `--help` at each level, and the bare command printing help and exiting 2. |
| [events-write-valid.txt](events-write-valid.txt) | One record written, its bytes, and the package's own reader returning the same kind and subject. |
| [events-write-invalid.txt](events-write-invalid.txt) | An invalid kind, an invalid subject and a missing argument, each exiting 2, naming the field and writing nothing. |
