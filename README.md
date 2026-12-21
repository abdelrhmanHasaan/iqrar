<p align="center">
  <img src="assets/icon.svg" width="104" height="104" alt="Iqrar: a record card with the approval carved out of it">
</p>

<h1 align="center">إقرار · Iqrar</h1>

**An Arabic message or a photo goes in. A structured record comes out. Nothing is written until a person approves it.**

<p align="center"><code>229 tests</code> &middot; <code>mypy --strict</code> &middot; the gate is a type, not a convention: an unapproved record cannot reach <code>commit</code>.</p>

Iqrar is a small Python library with one pipeline and four named stages:

```
   read            extract           hold              commit
   ────            ───────           ────              ──────
Arabic text   →  typed record  →  waits for a   →  written once,
a transcript     against your     person to        and only after
or an image      schema           approve           that approval
```

The middle stage is the point. A record that has not been approved cannot reach
`commit`, and that is enforced by the **type** of the argument, not by a comment,
a flag, or a convention: `Pipeline.commit` takes an `ApprovedRecord`, and the only
way to get one is `Pipeline.approve`. A `PendingRecord` is a different class, so
the call does not type-check, and a runtime check stops it even if you silence the
type checker.

It is deliberately not a product. There is no site supervisor, no clinic, no
ledger app. Those are three examples in `examples/` that describe the same shape:
a message that arrives unstructured, a record that needs to be right, and a human
who signs off before it counts.

- **Offline by default.** The shipped extractor is a deterministic Arabic parser,
  not an API call. No key, no network, no model download.
- **Typed.** `mypy --strict` passes on the package, and there is a test that
  proves the type checker rejects an unapproved commit.
- **Honest about evidence.** Every value carries the exact substring it came
  from, so the person approving can see why the machine believed it.
- **Boring storage.** A SQLite append-only event log, or an in-memory one, with
  the same state machine in both.

![A record waiting for approval, with the evidence underlined under each value](assets/captures/01-extracted.png)

![The receipt printed after the commit, with the payload digest and the ledger sequence](assets/captures/03-committed.png)

Both captures are the page that `python -m iqrar serve --open` opens on your own
machine. It is not a hosted app: the page calls the real library through a local
server, because the point is to watch the rules hold, not to look at a picture of
them.

---

## Install

```bash
pip install .
```

That is the whole install. Python 3.10 or newer, no dependencies.

**The honest limit, up front:** the shipped extractor was measured on about forty
sentences I wrote myself and one generated receipt, not on real Egyptian messages.
It is thin wherever a real message is messier than my examples, and the approval
step is what catches that. The evidence span and the confidence on every value
exist to make the gap visible rather than to hide it.

For the image path you also need the Tesseract binary (the Arabic and English
models ship inside the package):

```bash
apt-get install tesseract-ocr      # macOS: brew install tesseract
```

---

## Use it

```python
from iqrar import Field, FieldType, MemoryLedger, Pipeline, RuleExtractor, Schema

schema = Schema("entry", (Field("amount", FieldType.MONEY), Field("vendor", FieldType.TEXT, hints=("من", "في"))))
pipeline = Pipeline(schema, RuleExtractor(), MemoryLedger())
pending = pipeline.submit("دفعت ١٢٠٠ جنيه في سوق الخضار امبارح")
receipt = pipeline.commit(pipeline.approve(pending, by="owner"))

print(receipt.values["amount"])   # 1,200.00 EGP
```

That is the five-line version, and it runs as written (`python examples/bookkeeping.py`
prints the record, the digest and the ledger sequence).

What each stage gives you:

```python
pending.values          # {'amount': Money(1200, 'EGP'), 'vendor': 'سوق الخضار'}
pending.confidence      # {'amount': 0.92, 'vendor': 0.99}
pending.evidence        # Evidence(field='amount', start=5, end=20, text='١٢٠٠ جنيه', rule='money.currency')
pending.missing         # () - required fields the extractor could not find
pending.source.text     # exactly what the extractor read (OCR output, for an image)

pipeline.amend(pending, "vendor", "سوق الخضار بالدقي", actor="reviewer")  # fix before approving
pipeline.approve(pending, by="owner")     # -> ApprovedRecord, frozen
pipeline.commit(approved)                 # -> Receipt, once
```

A durable ledger instead of memory:

```python
from iqrar import SqliteLedger
pipeline = Pipeline(schema, RuleExtractor(), SqliteLedger("records.db"))
```

---

## The rules it enforces

| # | Rule | Where it lives | Test |
|---|------|----------------|------|
| 1 | A pending record cannot be committed | `commit(record: ApprovedRecord)` + `isinstance` check | `test_pipeline.CommitNeedsApprovalTests`, `test_types` (mypy) |
| 2 | Only a person's approval creates an `ApprovedRecord` | sealed constructors, `approve(..., by=...)` | `test_records.SealTests` |
| 3 | A required field must be filled before approval | `IncompleteRecordError` | `test_pipeline.ApprovalTests` |
| 4 | An approval commits once, and only once | ledger transition + per-record commit latch | `test_pipeline.CommitOnceTests` |
| 5 | A rejected record cannot be resurrected | no `approve` on `RejectedRecord`, state machine refuses | `test_pipeline.RejectionTests` |
| 6 | The committed values are the approved values | approval digest re-checked at commit | `test_pipeline.TamperTests` |
| 7 | The same input twice is one record | `UNIQUE(submission_key)` in the ledger | `test_idempotency`, `test_ledger` |
| 8 | Every state change is an event with an actor and a time | append-only ledger | `test_ledger.LedgerContract` |

The fourth one deserves a note, because "once" has two halves. In the process, the
`ApprovedRecord` carries a latch, so a second `commit` fails before the ledger is
even asked. In storage, a partial unique index allows one `committed` event per
record, so two workers retrying at the same moment cannot both win. Both are
tested, including ten threads racing on the same SQLite file.

---

## The browser face

A page that runs the real library, so the approval step can be seen instead of
described:

```bash
python -m iqrar serve --open
```

One command. It starts a local server on `127.0.0.1:8000`, serves `docs/index.html`,
and exposes eight JSON endpoints that call the library. The face has no build step,
no framework and no CDN: it is one HTML file.

![The record after approval: the stamp, the evidence under each value, and the ledger](assets/captures/02-approved.png)

What you can do there:

1. Paste an Arabic sentence (or pick one of the samples), choose a schema, and
   press **اقرأ واستخرج**. The record appears with the source text underneath,
   each extracted value underlined where it came from.
2. Edit any field. The amendment goes through `pipeline.amend`, so it is recorded
   as an event with an actor.
3. Press **اعتماد** to approve, or **رفض** to reject. A rejected record loses its
   approve button for good, because the object the server holds is a
   `RejectedRecord` and there is no verb that takes one.
4. Press **تثبيت السجل** to commit. A receipt prints with the payload digest and
   the ledger sequence number. Pressing it again shows the refusal.
5. Upload a photo of a receipt (or use the bundled sample) to watch OCR feed the
   same pipeline. Tesseract reads it locally; nothing leaves the machine.
6. The **rules** panel at the bottom has a *try it* button for each rule. Each one
   performs the forbidden call and prints the exception the library raised.

The server is a demo: no authentication, no pagination, a temporary ledger unless
you pass `--db`. Do not put it on a public port.

---

## How extraction works

`RuleExtractor` is a real parser, not a stub. For a given text and schema it:

1. **Normalises** the Arabic without losing offsets: strips harakat and tatweel,
   folds `أ إ آ` to `ا`, `ى` to `ي`, `ة` to `ه`, converts `٠-٩` to ASCII, and
   removes the bidi control characters that OCR output is full of. Every match
   still maps back to the exact characters the person wrote.
2. **Reads numbers** written three ways: ASCII digits, Arabic-Indic digits, and
   words (`ألف وميتين` → 1200, `تلات آلاف` → 3000, `سبعة ونص` → 7.5), including
   both separator conventions (`1,200.50` and `1.200,50`).
3. **Resolves dates** from relative words (`امبارح`, `بكرة`, `بعد بكرة`), weekdays
   with qualifiers (`الخميس الجاي`, `السبت اللي فات`), numeric dates (`١٥/٠٣/٢٠٢٦`),
   and day-with-month-name (`١٥ مارس`, `١٥ آذار`).
4. **Reads clock times**: `٧:٣٠`, `٤ العصر`, `١٠ الصبح`, `الساعة ٧ ونص بالليل`.
5. **Finds money** with its currency (`١٢٠٠ جنيه`, `2,400 EGP`, `$1200`), and
   refuses to treat a bare number as an amount unless a schema hint anchors it.
6. **Normalises phones** to E.164 (`٠١٠٩٣٤١١٦١١` → `+201093411611`).
7. **Captures anchored text**: after a hint word, up to three words, stopping at
   a date, a number, a currency or a preposition.
8. **Assigns** values to fields by score, so a hinted amount beats an unhinted
   one, and no value fills two fields.

Confidence is not a probability. It is the strength of the rule that fired: 0.92
for an amount with a currency word, 0.45 for a bare number that only got in
because something had to. Its only job is to tell a reviewer where to look first.

### Bring your own extractor

```python
from iqrar import Extraction, Evidence, Schema

class MyExtractor:
    name = "my-model/1"          # recorded on every record; change it when rules change

    def extract(self, text: str, schema: Schema) -> Extraction:
        ...                      # call a local model, a remote one, whatever
        return Extraction(
            values={"amount": Money(Decimal("1200"), "EGP")},
            evidence=(Evidence(field="amount", start=7, end=20, text=text[7:20], rule="model"),),
            confidence={"amount": 0.8},
            missing=tuple(n for n in schema.required if n not in values),
        )
```

The protocol asks two things: be deterministic for a given text and schema (so
that idempotency means something), and report where each value came from (so that
a person can check it). The extractor name is part of the idempotency key, so a
new model version does not silently reuse old records.

### Describing a domain

A schema is a name, a version, and fields. A field is a name, a type, an optional
label, and the words that introduce it:

```python
CLINIC_BOOKING = Schema(
    name="clinic_booking",
    title="حجز عيادة",
    fields=(
        Field("patient", FieldType.TEXT, label="المريض", hints=("مع", "المريض", "اسمي")),
        Field("phone", FieldType.PHONE, label="الموبايل", hints=("رقم", "موبايل")),
        Field("date", FieldType.DATE, label="اليوم", hints=("يوم", "تاريخ")),
        Field("time", FieldType.TIME, label="الساعة", hints=("الساعة",)),
        Field("doctor", FieldType.TEXT, label="الدكتور", hints=("دكتور",), required=False),
    ),
)
```

The three example schemas live in `src/iqrar/examples.py`: a bookkeeping entry, a
clinic booking, and an invoice line. Nothing in the library imports them; they are there
so the demo and the examples have something real to run against.

---

## Project layout

```
src/iqrar/
  schema.py     Schema, Field, FieldType
  values.py     Money and the typed values, with JSON round-trip
  arabic.py     normalisation with offset-preserving index map
  numbers.py    digits and spelled-out Arabic numbers
  dates.py      dates, weekdays, relative days, clock times
  extract.py    Extractor protocol + RuleExtractor
  records.py    PendingRecord / ApprovedRecord / RejectedRecord / Receipt
  ledger.py     Ledger protocol, MemoryLedger, SqliteLedger
  pipeline.py   read → extract → hold → commit, and the rules
  readers.py    text pass-through and local Tesseract OCR
  serve.py      the demo server behind docs/index.html
  cli.py        iqrar serve / demo / version
tests/          229 tests, standard library unittest
docs/           the browser face and the sample receipt
examples/       runnable scripts, one per idea
```

Tests: `python -m unittest discover -s tests -t .` → **229 tests, all passing**
(3.5 seconds, no network). Type check: `python -m mypy` → clean under `strict`.

---

## Challenges and trade-offs

This section is the longest on purpose. The approval model sounds simple and is
not, and most of the interesting decisions were about what to refuse to build.

### The type is the rule, and the type was hard to make honest

The first version had one `Record` class with a `state` field, and `commit` checked
`if record.state != "approved": raise`. That is a comment with extra steps. It
survives `# type: ignore`, it survives a dict that was deserialised by hand, and
it invites `record.state = "approved"` from anywhere in the codebase.

The second version split the states into four classes. That immediately raised a
question the flag version never asked: *who can create an `ApprovedRecord`?* If the
constructor is public, the type proves nothing, because any caller can build one.
So the constructors are sealed with a module-private token:

```python
_SEAL = object()

class Record:
    def __init__(self, *, id, ..., _seal=None):
        if _seal is not _SEAL:
            raise TypeError("records are created by Pipeline.submit / approve / reject")
```

`Pipeline` is the only module that holds `_SEAL`, so `approve` is the only door to
the approved type. `PendingRecord` and `ApprovedRecord` are siblings, not parent
and child, so a parameter typed `ApprovedRecord` cannot accept a pending one. A
test constructs a `PendingRecord` directly and asserts the refusal, and a second
test runs `mypy` on a snippet that commits a pending record and asserts the type
checker rejects it with an `ApprovedRecord` mismatch. That second test is the one
that actually proves "enforced by the type"; the runtime check is the belt.

Two things I gave up here:

- **Generics that read nicely.** `Record` is generic over the payload type, so a
  caller can write `PendingRecord[BookkeepingEntry]` and get typed field access.
  But `Pipeline` being generic meant every caller had to annotate the variable
  (`pipeline: Pipeline[object] = Pipeline(...)`) or `mypy --strict` complained
  with "Need type annotation". The five-line example has to work for a reader who
  is not running mypy at all, so `Pipeline` is not generic: it returns
  `PendingRecord[Any]`. The typing is still there where it matters (the state
  classes), and it is gone where it was only ceremony.
- **A `Committed` type.** A committed record is currently an `ApprovedRecord` with
  a latch set, which is the one mutable thing in the library. A proper design has
  a fourth class, `Committed`, and a `Receipt` that holds it. I did not do that
  because the latch has to be shared with the object the caller still holds: after
  `commit(approved)`, the caller's `approved` variable must report
  `state == "committed"`, and returning a new object would leave a stale handle
  that looks committable. A mutable latch was the smaller lie.

### "Once and only once" is two problems, not one

In-process, "once" is easy: a boolean on the object. Across processes, it is not,
because two workers can both read `state == approved`, both decide they are the
one, and both append. The library handles this at the storage layer: writes take
`BEGIN IMMEDIATE`, the state is read inside the same transaction, and a partial
unique index allows at most one `committed` event per record. The test that
matters runs ten threads against one SQLite file and asserts one record.

That test found a real bug that a single-threaded suite would never have found.
The ledger shared one `sqlite3.Connection` between threads with
`check_same_thread=False`, and only the writes took the lock. So a reader could
see another thread's *uncommitted* rows on the same connection: a record row
without its `created` event, which surfaced as "has a key but no events". The fix
was to take the lock on every read too. It is a good example of why concurrency
claims need a test that actually runs concurrently.

### Idempotency is a definition, not a feature

"The same input submitted twice must not create two records" begs the question:
the same as what? I settled on a key over four things:

```
sha256(schema.fingerprint | extractor.name | source kind | source digest)
```

where the source digest is over the **normalised** text, so `١٢٠٠` and `1200`, or
a stray double space, do not produce a second record. The consequences are worth
being explicit about:

- A retry that fixes a typo in the message is a *new* record, not a duplicate.
  That is correct for a message (it is different words) and wrong for a flaky
  network retry that re-encodes the text. There is no way to satisfy both without
  a caller-supplied idempotency key, which is the obvious extension.
- A schema version bump produces new records for old inputs. That is deliberate:
  the fields changed, so the old record is not the same record. It does mean the
  ledger needs a migration story before this is used in anger, and I did not
  build one.
- Resubmitting an input whose record has already been decided raises
  `AlreadyDecidedError` with the existing id and state, rather than returning the
  decided record. A retry that looks like a failure is uncomfortable, but
  silently handing back a committed record to a caller that expected a fresh
  pending one is worse.

One more: `duplicate=True` is a property of the *submission*, not of the record,
and it is excluded from the digest. It is the only field on a record that says
something about the call rather than the data.

### The extractor is where the honesty lives

A deterministic parser over Arabic is a pile of specific decisions, and every one
of them is a place to be wrong in a way that looks confident:

- **`جم` is grams, not money.** I had it as a currency code for Egyptian pounds
  until the receipt sample extracted `500.00 EGP` from `جبنة بيضاء 500 جم` —
  five hundred grams of white cheese became five hundred pounds. The fix was to
  drop the abbreviation and keep `ج.م`, and to add a test with grams in it.
- **Arabic currency words next to digits confuse OCR.** `247.50 جنيه` is read back
  as `0 جنيه` by Tesseract, consistently, at every resolution and PSM mode I
  tried; `247.50 EGP` reads perfectly. That is why the sample receipt in this
  repo prints `EGP`, which is also what a real Egyptian tax invoice often does.
  The library accepts both spellings when you type them.
- **Bidi marks.** Tesseract wraps words in U+200F/U+200E, which glued itself to
  `الاجمالي` and stopped it matching the hint, so the total silently landed on a
  different number. Normalisation now strips the whole bidi control block.
- **A bare number is not an amount.** The first version scored any number at 0.55,
  which was above the assignment threshold, so `الساعة ٧` filled the amount field
  with 7.00 EGP. Now a number with no currency and no hint scores 0.45 and is left
  out, and numbers inside a date or a time are excluded entirely.
- **A bare period word is not a time.** `الظهر` can be noon, `المغرب` can be a
  country. I removed the rule that turned them into times, and the reviewer fills
  the field instead.
- **The year is a guess.** `١٥ مارس` with no year resolves to the current year, and
  to the previous year if that would be more than 60 days in the future, on the
  theory that records are usually about the past. A message in December saying
  "5 January" almost certainly means next year, and this gets it wrong. It is
  documented, it carries a lower confidence, and it is the first thing I would
  replace with a caller-supplied "reference date" policy.
- **Hint words capture whatever follows them.** `مفيش أي أرقام في الرسالة دي`
  yields a vendor of `الرسالة دي`, because `في` is a vendor anchor and the words
  after it look like a phrase. I kept this as a *test* rather than hiding it: it
  is the clearest demonstration of why the approval step exists, and the evidence
  span makes it visible in one glance.

The alternative to all of this is a small language model, which would get more
right and would also be a download, a runtime dependency and a source of
non-determinism that breaks idempotency. The protocol exists so that a caller who
wants the model can have it without the library choosing for them.

### What I gave up in the approval model

- **No un-approve.** Once approved, the only ways out are commit, or a new record.
  A compensating "reversal" record would be the accounting-correct answer, and it
  is not here.
- **No post-approval edit.** The approved payload is frozen and its digest is
  re-checked at commit. If you spot a mistake after approving, you reject nothing
  and edit nothing: you start again. Annoying, and the right default for money.
- **No partial approval.** All fields or none. Real review sometimes means "this
  line is fine, that line is not", which would need per-field approval state and a
  much more complicated commit.
- **No multi-party approval.** One name, one decision. `by` is a string, not an
  identity: the library records who *claims* to have approved, and does not
  authenticate anyone. That belongs to whatever calls it.
- **No rollback of a commit.** The ledger is append-only and there is no delete.
  A wrong commit is a fact that stays, which is the honest model for a bookkeeping
  entry and a real operational problem for everything else.

### The browser face, and the temptation not to build it honestly

The face could have been a static page with three hard-coded records and a
`setTimeout` for the commit animation. It would have looked identical in a
screenshot and proved nothing. Instead the page calls the real library through six
endpoints, which forced two decisions:

- **A server, because the extractor is Python.** The alternative was
  re-implementing the parser in JavaScript, which would have meant two
  implementations that drift. `python -m iqrar serve` is one command and the
  README says so.
- **The rules panel exists so the demo can fail on purpose.** Each rule has a
  button that performs the forbidden call and prints the real exception. If the
  library ever regresses, the demo shows it rather than hiding it.

The face is also where the evidence design pays off: every value is underlined in
the source text it came from, so the reviewer's question "why does it think that?"
is answered by looking, not by trusting.

### What I would do differently

1. **A `Committed` type and an immutable commit**, with the caller's handle
   updated through the receipt rather than a latch.
2. **A caller-supplied idempotency key** alongside the content hash, for the
   network-retry case the content hash cannot distinguish from an edit.
3. **A schema migration story**, so bumping a field's type does not orphan the
   records already committed under the old version.
4. **An evaluation harness.** Right now the extractor is tested by example. A
   labelled set of a few hundred real Egyptian messages with per-field precision
   and recall would turn "it seems to work" into a number, and would make the
   rule-based parser's limits visible instead of anecdotal.
5. **A reference-date policy** for relative dates, supplied by the caller, instead
   of the 60-day heuristic.
6. **A second shipped extractor**, a tiny local model behind the same protocol, so
   the trade-off between deterministic rules and a model is measurable rather than
   argued.

---

## Licence

MIT for the code. The bundled OCR models
(`src/iqrar/data/ara.traineddata`, `eng.traineddata`) are Apache-2.0 from the
[Tesseract](https://github.com/tesseract-ocr/tessdata_fast) project; see
`src/iqrar/data/ATTRIBUTION.md`. Tesseract itself is not bundled.
