"""Where the numbers come from. One of these per paper; the registry is shared.

Everything the registry's `recompute` expressions may refer to has to be in the
dict this returns. `return locals()` keeps that automatic: adding an
intermediate frame here makes it available to the registry without a second
edit.
"""
import pandas as pd

D = "data"


def namespace():
    rates = pd.read_csv(f"{D}/rates.csv")
    sig = rates[rates.p_value < 0.05]
    return locals()
