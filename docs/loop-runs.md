# Resuming a compiler feedback run

Keep the batch file, assembly and output directory private. Use an empty
output directory on a local filesystem supporting POSIX locks. Inspect
prompts offline with `--dry-run` first. Each input is keyed by release,
program and address. Identical inputs collapse and conflicting entries fail.

On a budgeted run, supply both `--budget` (cumulative dollars for this
directory) and `--reserve-usd` (a conservative upper estimate for **one**
request). Include prompt, cache writes, reasoning and maximum output at the
provider's rates. Workers wait when outstanding reservations occupy the
remaining budget. A provider can charge more than estimated. That stops new
requests, but already submitted requests can still incur charges. Claude
amounts are estimates using the local price table. Check actual billing.

To resume, repeat the same command with `--resume`. Keep the ordered batch,
model, provider, release and generation settings unchanged. You can change
parallelism and increase a cumulative budget. Keep inputs and compiler
settings stable. A changed prompt for a saved round fails replay. A new
directory is a separate run and has no knowledge of earlier charges.

* Completed functions are skipped, including exhausted and stalled attempts.
* Budget pauses and interrupted compilations replay saved responses locally.
  Only new rounds send requests. The optional Claude ledger covers new calls
  recorded at normal process exit or exception handling. After a hard kill,
  reconcile the ledger against receipts before starting another run.
* Each work directory holds a request receipt per round. A pending receipt
  has a digest and reservation. A completed receipt also contains usage,
  the provider and the visible answer. Unknown charges block resume. Check
  provider records before any retry. Preserve the directory as evidence
  and exclude unresolved tasks from any new batch. No automatic network
  retries are made.
* Each function has an atomic result checkpoint. The directory's
  `results.jsonl` snapshot refreshes every 25 completions and at exit.
  After a hard kill resume before integrating. Pass the run directory
  to `integrate.py` to resolve scoped matches. Legacy flat directories
  remain readable for integration and cannot be resumed.

A matched checkpoint means trycc returned zero and any configured host
check passed. It can still contain unchecked relocations. Inspect the
status and verify the integrated build before reporting a byte match.
