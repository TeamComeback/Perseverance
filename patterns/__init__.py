"""Patterns: a separate agent that finds, follows, tracks, studies, dissects and assembles NBA game trends and prop
trends, and only surfaces the ones with high conviction.

It lives next to the Perseverance agent (`agent/`), reads only files Perseverance already saves (zero Odds API credits),
keeps its own state under docs/data/patterns/, and never places or changes a bet. Run it with `python -m patterns daily`.
"""
