"""Stress set naming shared with the scenario repository, which builds the variants.

Only `groups` lives here: the knob tables and how variant ids and report groups are formed.
`harness bench run` reads them to group and order variant runs; `harness run` refuses variants.
"""
