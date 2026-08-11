# claimcheck

**Every number in your paper, declared once, checked against the data and against the text.**

By the eighth revision, the abstract says 37.5% and Table 2 says 35.8%. The
analysis was re-run, the figure was updated, the table was updated, three
sentences in the Results were updated — and the abstract was missed. A reviewer
sees it immediately, and the damage is not that one number is wrong. It is that
they now doubt every other number you wrote.

This is not carelessness. It is what happens when the same value is transcribed
into six places and only five of them are edited.

## What it does

Numbers drift in two different ways, and catching only one of them is what most
homegrown checking scripts do:

| | what goes wrong | what catches it |
|---|---|---|
| **recompute** | the analysis changed, the prose did not | evaluate the value from the result files and compare with what the manuscript states |
| **scan** | one section was updated, another kept the old value | search the manuscript for wording that a previous run superseded |

claimcheck runs both from a single registry. Each number is declared once,
with two things attached: how to recompute it, and how it is written in the
prose. Nothing is stated in two places, so nothing can disagree with itself.

## Quick start

```
pip install pyyaml pandas
python claimcheck.py example/claims.yml
```

The example is a small shoreline-change study whose analysis was re-run and
whose manuscript was only partly updated. Two failures are planted in it:

```
=== Results ===
  [PASS] transects analysed                    manuscript       16  recomputed    16.00
  [PASS] mean shoreline change rate            manuscript    -1.24  recomputed    -1.24 m/yr
  [PASS] share eroding, significant at 0.05    manuscript     37.5  recomputed    37.50 %
  [FAIL] rate minimum                          manuscript    -8.40  recomputed    -8.63 m/yr
  [PASS] rate maximum                          manuscript     2.10  recomputed     2.10 m/yr

5 of 6 recomputed checks passed.

DRIFT SCAN — every hit below is a stale value still in the text

  !! '35.8%'         superseded by 37.5%    [share eroding, significant at 0.05]
     final_results.md:4  affected 35.8% of the sample.

  !! 'erosion rate'  superseded by shoreline change rate
     final_results.md:15  The erosion rate was highest along the northern half.
```

The first is a value the analysis no longer supports. The second is a stale
percentage still sitting in the abstract. Exit code is 1 if either kind of
problem is found, so this drops into a pre-commit hook or CI unchanged.

## The registry

```yaml
- id: eroding_share
  section: Results
  what: "share eroding, significant at {alpha}"
  params: {alpha: 0.05}
  expect: "37.5"                                   # what the manuscript states
  unit: "%"
  tol: 0.05                                        # absolute, in the value's units
  recompute: (rates.p_value < {alpha}).mean() * 100
  text: "37.5%"                                    # how the prose writes it
  superseded: ["35.8%"]                            # left behind by an earlier run
```

Four things are worth knowing before you write your own:

- **`expect` is a quoted string.** A median written as `0.00` is a statement
  about precision. YAML would parse it to a float and drop the trailing zero,
  and the scan needs the literal form anyway.
- **`text` is not derived from `expect`, ever.** `2449` appears as `2,449`,
  `64.0` as `64%`, `-2.4` as `−2.4` with U+2212. Give a list when the prose
  uses more than one form.
- **`params` hoists magic numbers.** A threshold that appears both in the label
  and in the expression will eventually be changed in one of them, and nothing
  will report it.
- **Repeated checks collapse.** `columns` / `rows` / `each` expands one entry
  into a check per row; see `cvi/claims_4_1.yml`, where 24 entries become 32
  checks.

Entries can also be `kind: assertion` (no value, just a condition that must
hold) or `kind: wording` (a phrase that was deliberately chosen, with the
rejected alternatives listed under `superseded`).

## providers.py

The registry is domain-agnostic; the computation is not. `recompute`
expressions are evaluated in the namespace this returns:

```python
def namespace():
    rates = pd.read_csv(f"{D}/rates.csv")
    sig = rates[rates.p_value < 0.05]
    return locals()
```

`return locals()` is the whole contract. Add an intermediate frame and it is
immediately available to the registry, with no second edit. Real papers build a
chain of these — a domain filter, then a quality screen, then a subset — and
that chain belongs in Python, not in YAML.

## What it does not do

- Reads Markdown only. No `.docx`, no `.tex`.
- Does not find numbers you never declared. The registry is the source of
  truth, and building it is manual work — roughly an hour per Results section.
- Does not know that `2.0` and `twice` are the same claim.
- Does not edit your manuscript. It only reports.

## Requirements

Python 3.7+, `pyyaml`. Your own `providers.py` brings whatever it needs to read
your results — `pandas` for the example.

Output is reconfigured to UTF-8 on start: the values being checked routinely
contain U+2212 and en dashes, which the default Windows console encoding cannot
represent.
