# Benchmarks

Micro-benchmarks for what Core pays per write class and per read. They answer two questions:
what does `Durable` cost against `Relaxed` on the disk that holds the database, and what does a
read cost while the single writer is busy. They are not a load test of Core.

## Run them

```sh
STORAGE_BENCH_DIR=/path/on/the/target/disk \
  go test -p 1 -run '^$' -bench . -benchtime 1000x -count 3 ./engine ./modules/coredata
```

`STORAGE_BENCH_DIR` selects the filesystem (default: the temporary directory). Every benchmark
creates its own database below it and removes it. Durable commits that change pages can require
a filesystem sync; SQLite and its VFS decide the actual calls, and an empty commit may issue none.
The numbers only mean something for the disk they ran on: repeat them on the
machine that will hold Core's database before choosing a class for a new write. `-benchtime
1000x` keeps runs comparable; the benchmarks that read first seed a history of 5,000 Runs, and
the batched one seeds 50,000, with durable commits.

What is timed:

- `engine`: `Store.Write` of one small row, alone and 100 rows per transaction, Durable and
  Relaxed; 16 concurrent callers; a document compare-and-set (`Batch`, canonical JSON, one
  index) in both classes; a point read with one reader, with four, and with four while a
  background goroutine commits durably.
- `modules/coredata`: `CreateRun` (Durable), `UpdateRunStatus` (Relaxed, one update per
  transaction and fifty), `FinishRun` (Durable), `GetRun` and `ListRuns` (a page of 50 of 5,000
  Runs of one target, with and without payloads). A Run carries about 2.3 KB of frozen inputs.

`durability-estimates/op` is the logical count reported by `Stats().DurabilityEstimates`: one per acknowledged
durable commit, including an empty one, none per relaxed commit, plus two per moving checkpoint.
It is not a count of actual `fsync` or `fdatasync` calls.
